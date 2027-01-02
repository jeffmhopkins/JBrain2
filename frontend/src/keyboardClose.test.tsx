import { render } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { KEYBOARD_PX, useBlurOnKeyboardClose } from "./keyboardClose";

class FakeViewport extends EventTarget {
  height = 800;
  width = 400;
  resize(height: number, width = this.width) {
    this.height = height;
    this.width = width;
    this.dispatchEvent(new Event("resize"));
  }
}

let view: FakeViewport;
const real = Object.getOwnPropertyDescriptor(window, "visualViewport");

beforeEach(() => {
  view = new FakeViewport();
  Object.defineProperty(window, "visualViewport", { configurable: true, value: view });
});
afterEach(() => {
  if (real) Object.defineProperty(window, "visualViewport", real);
  else Reflect.deleteProperty(window, "visualViewport");
});

function Box() {
  const ref = useRef<HTMLTextAreaElement>(null);
  useBlurOnKeyboardClose(ref);
  return <textarea ref={ref} aria-label="box" />;
}

function focused() {
  const { getByLabelText } = render(<Box />);
  const el = getByLabelText("box");
  el.focus();
  return el;
}

describe("useBlurOnKeyboardClose", () => {
  it("lets go of focus once the keyboard is put away", () => {
    const el = focused();
    view.resize(450);
    expect(document.activeElement).toBe(el);
    view.resize(800);
    expect(document.activeElement).not.toBe(el);
  });

  it("keeps focus while the keyboard stays up and the address bar slides", () => {
    const el = focused();
    view.resize(450);
    view.resize(450 + KEYBOARD_PX - 10);
    expect(document.activeElement).toBe(el);
  });

  it("takes a turn of the phone as a new baseline, not the keyboard closing", () => {
    const el = focused();
    view.resize(300, 400);
    view.resize(700, 800);
    expect(document.activeElement).toBe(el);
  });

  it("does nothing to a box that was never focused", () => {
    const { getByLabelText } = render(<Box />);
    const other = document.createElement("input");
    document.body.append(other);
    other.focus();
    view.resize(450);
    view.resize(800);
    expect(document.activeElement).toBe(other);
    expect(getByLabelText("box")).not.toBe(document.activeElement);
    other.remove();
  });

  it("measures from the focus, not from a keyboard that was up before it", () => {
    const { getByLabelText } = render(<Box />);
    view.resize(450);
    const el = getByLabelText("box");
    el.focus();
    view.resize(500);
    expect(document.activeElement).toBe(el);
  });
});
