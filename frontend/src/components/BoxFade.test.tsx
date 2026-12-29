import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FADE_MS } from "../streamFade";
import { carried, changed, wordsOf } from "./BoxFade";
import { Omnibox } from "./Omnibox";

describe("what changed", () => {
  it("finds text put in at the end, in the middle, or over a selection", () => {
    expect(changed("Hello", "Hello there")).toEqual({ at: 5, was: "", text: " there" });
    expect(changed("Hello world", "Hello big world")).toEqual({ at: 6, was: "", text: "big " });
    expect(changed("one two", "one six")).toEqual({ at: 4, was: "two", text: "six" });
    expect(changed("same", "same")).toBeNull();
  });

  it("ripples a burst's words, spaces riding with the word after them", () => {
    const words = wordsOf(" big red dog", 4, 1000);
    expect(words.map((w) => [w.start, w.end])).toEqual([
      [4, 8],
      [8, 12],
      [12, 16],
    ]);
    expect(words[0]?.t0).toBe(1000);
    expect((words[2]?.t0 ?? 0) > 1000).toBe(true);
  });

  it("does not fade a word the eye already saw, whatever its case or stop", () => {
    const words = wordsOf("Hello world. Again", 0, 0, new Set(["hello", "world"]));
    expect(words.map((w) => w.start)).toEqual([12]);
  });

  it("lets a letter typed onto a fading word join it, and moves the words after", () => {
    const live = [
      { start: 0, end: 2, t0: 0 },
      { start: 5, end: 9, t0: 0 },
    ];
    expect(carried(live, { at: 2, was: "", text: "l" }, 10)).toEqual([
      { start: 0, end: 3, t0: 0 },
      { start: 6, end: 10, t0: 0 },
    ]);
    // A word the change touched, or one already up, is done.
    expect(carried(live, { at: 6, was: "ab", text: "" }, 10)).toEqual([
      { start: 0, end: 2, t0: 0 },
    ]);
    expect(carried(live, { at: 20, was: "", text: "x" }, FADE_MS)).toEqual([]);
  });
});

describe("the box", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const draw = () =>
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        busy={false}
      />,
    );
  const fading = () =>
    [...document.querySelectorAll(".box-fade .box-fade-word")].map((w) => w.textContent);

  it("shows new words through a fading copy, then is itself again", () => {
    draw();
    const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
    box.style.setProperty("--x", "1");
    fireEvent.change(box, { target: { value: "Hi there" } });
    expect(fading()).toEqual(["Hi", " there"]);
    expect(box.style.color).toBe("transparent");
    act(() => {
      vi.advanceTimersByTime(FADE_MS + 500);
    });
    expect(document.querySelector(".box-fade")).toBeNull();
    expect(box.style.color).toBe("");
  });

  it("keeps the copy in the box's own color through a second change mid-fade", () => {
    draw();
    const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
    const own = getComputedStyle(box).color;
    fireEvent.change(box, { target: { value: "Hi" } });
    fireEvent.change(box, { target: { value: "Hi there" } });
    const copy = document.querySelector(".box-fade") as HTMLElement;
    expect(copy.style.color).toBe(own);
    expect(box.style.caretColor).toBe(own);
    expect(fading()).toEqual(["Hi", " there"]);
  });

  it("does not blink live words when their phrase lands over them", () => {
    draw();
    const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "hello world" } });
    act(() => {
      vi.advanceTimersByTime(FADE_MS + 500);
    });
    // The live words are cleared, then the phrase lands with its own case and stop.
    fireEvent.change(box, { target: { value: "" } });
    fireEvent.change(box, { target: { value: "Hello world. Again" } });
    expect(fading()).toEqual([" Again"]);
  });

  it("fades a typed word as one, not letter by letter", () => {
    draw();
    const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
    for (const v of ["h", "hi", "hi ", "hi t", "hi to"])
      fireEvent.change(box, { target: { value: v } });
    expect(fading()).toEqual(["hi", "to"]);
  });

  it("does not fade a word the keyboard composes letter by letter", () => {
    draw();
    const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
    fireEvent.compositionStart(box);
    fireEvent.compositionUpdate(box);
    for (const v of ["H", "He", "Hel"]) fireEvent.change(box, { target: { value: v } });
    expect(document.querySelector(".box-fade")).toBeNull();
    expect(box.style.color).toBe("");
    fireEvent.compositionEnd(box);
    fireEvent.change(box, { target: { value: "Hel and more" } });
    expect(fading()).toEqual([" and", " more"]);
  });

  it("fades the words a keyboard's live dictation composes, phrase after phrase", () => {
    draw();
    const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
    fireEvent.compositionStart(box);
    fireEvent.compositionUpdate(box);
    // Word by word, as the keyboard eases them in: short words too.
    for (const v of ["How's", "How's it", "How's it going"])
      fireEvent.change(box, { target: { value: v } });
    expect(fading()).toEqual(["How's", " it", " going"]);
    fireEvent.compositionEnd(box);
    act(() => {
      vi.advanceTimersByTime(FADE_MS + 500);
    });
    // The next phrase, composed again after the first was committed.
    fireEvent.compositionStart(box);
    fireEvent.compositionUpdate(box);
    fireEvent.change(box, { target: { value: "How's it going testing" } });
    expect(fading()).toEqual([" testing"]);
    fireEvent.change(box, { target: { value: "How's it going testing 1, 2, 3" } });
    expect(fading()).toEqual([" testing", " 1,", " 2,", " 3"]);
  });

  it("keeps a composed word's completion or correction solid", () => {
    draw();
    const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "hel" } });
    act(() => {
      vi.advanceTimersByTime(FADE_MS + 500);
    });
    fireEvent.compositionStart(box);
    fireEvent.compositionUpdate(box);
    fireEvent.change(box, { target: { value: "helicopter" } });
    fireEvent.change(box, { target: { value: "helicoptor" } });
    expect(document.querySelector(".box-fade")).toBeNull();
  });

  it("still fades a phrase when the keyboard only opened a composition on a resting caret", () => {
    draw();
    const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
    fireEvent.compositionStart(box);
    fireEvent.change(box, { target: { value: "Picked up" } });
    expect(fading()).toEqual(["Picked", " up"]);
  });
});
