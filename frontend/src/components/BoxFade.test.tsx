import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FADE_MS } from "../streamFade";
import { inserted, wordsOf } from "./BoxFade";
import { Omnibox } from "./Omnibox";

describe("what went in", () => {
  it("finds text put in at the end, in the middle, or over a selection", () => {
    expect(inserted("Hello", "Hello there")).toEqual({ at: 5, text: " there" });
    expect(inserted("Hello world", "Hello big world")).toEqual({ at: 6, text: "big " });
    expect(inserted("one two", "one six")).toEqual({ at: 4, text: "six" });
  });

  it("is nothing for a change that only took text out", () => {
    expect(inserted("Hello there", "Hello")).toBeNull();
    expect(inserted("Hello", "")).toBeNull();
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
});

describe("the box", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("shows new words through a fading copy, then is itself again", () => {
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
    const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "Hi there" } });
    const words = document.querySelectorAll(".box-fade .box-fade-word");
    expect([...words].map((w) => w.textContent)).toEqual(["Hi", " there"]);
    expect(box.style.color).toBe("transparent");
    act(() => {
      vi.advanceTimersByTime(FADE_MS + 500);
    });
    expect(document.querySelector(".box-fade")).toBeNull();
    expect(box.style.color).toBe("");
  });
});
