import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  Backlinks,
  ComposerRefRows,
  InlineEdit,
  type MenuOpen,
  MessageMenu,
  RefHooks,
  placeMenu,
  startSelecting,
  useMessageLongPress,
} from "./MessageMenu";

const column = { left: 0, right: 400, top: 0, bottom: 800 };

describe("placeMenu", () => {
  it("goes under the message, as wide as the column, caret 40px in from the bubble's side", () => {
    const r = { top: 100, bottom: 140, left: 12, right: 300, height: 40 };
    const p = placeMenu(r, column, false, 10, 800);
    expect(p).toMatchObject({ left: 12, width: 376, top: 150, caret: 40 });
    const mine = placeMenu({ ...r, left: 200, right: 388 }, column, true, 10, 800);
    expect(mine.left).toBe(12);
    expect(mine.caret).toBe(388 - 12 - 40 - 12);
  });

  it("goes over the message when the column's foot has no room", () => {
    const p = placeMenu(
      { top: 700, bottom: 760, left: 12, right: 200, height: 60 },
      column,
      false,
      5,
      800,
    );
    expect(p.top).toBeUndefined();
    expect(p.bottom).toBe(800 - 700 + 10);
  });

  it("anchors a reply taller than half the screen at the finger", () => {
    const p = placeMenu(
      { top: -200, bottom: 900, left: 12, right: 388, height: 1100 },
      column,
      false,
      500,
      800,
    );
    expect(p.top).toBe(-200 + 500 + 10);
  });
});

function Harness({ onOpen }: { onOpen: (o: MenuOpen) => void }) {
  const [el, setEl] = useState<HTMLElement | null>(null);
  useMessageLongPress(el, onOpen);
  return (
    <main ref={setEl}>
      <div className="bubble" data-msg="3">
        hello <a href="#x">link</a>
      </div>
    </main>
  );
}

describe("useMessageLongPress", () => {
  afterEach(() => vi.useRealTimers());

  it("opens on a held press, not on a moved one or one on a link", () => {
    vi.useFakeTimers();
    const onOpen = vi.fn();
    render(<Harness onOpen={onOpen} />);
    const bubble = screen.getByText(/hello/);
    fireEvent.pointerDown(bubble, { button: 0, clientX: 10, clientY: 10 });
    act(() => vi.advanceTimersByTime(500));
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onOpen.mock.calls[0]?.[0].index).toBe(3);

    fireEvent.pointerDown(bubble, { button: 0, clientX: 10, clientY: 10 });
    fireEvent.pointerMove(bubble, { clientX: 10, clientY: 40 });
    act(() => vi.advanceTimersByTime(500));
    expect(onOpen).toHaveBeenCalledTimes(1);

    fireEvent.pointerDown(screen.getByText("link"), { button: 0 });
    act(() => vi.advanceTimersByTime(500));
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("leaves a mouse's held press to select text", () => {
    vi.useFakeTimers();
    const onOpen = vi.fn();
    render(<Harness onOpen={onOpen} />);
    fireEvent.pointerDown(screen.getByText(/hello/), { button: 0, pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(500));
    expect(onOpen).not.toHaveBeenCalled();
  });

  it("opens on a right-click and takes the native menu", () => {
    const onOpen = vi.fn();
    render(<Harness onOpen={onOpen} />);
    const ev = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
    screen.getByText(/hello/).dispatchEvent(ev);
    expect(ev.defaultPrevented).toBe(true);
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("swallows the click a finger's release sends after the menu opened", () => {
    vi.useFakeTimers();
    const onOpen = vi.fn();
    const clicked = vi.fn();
    render(<Harness onOpen={onOpen} />);
    const bubble = screen.getByText(/hello/);
    bubble.addEventListener("click", clicked);
    fireEvent.pointerDown(bubble, { button: 0 });
    act(() => vi.advanceTimersByTime(500));
    fireEvent.click(bubble);
    expect(clicked).not.toHaveBeenCalled();
    fireEvent.click(bubble);
    expect(clicked).toHaveBeenCalledTimes(1);
  });
});

function menu(over: Partial<Parameters<typeof MessageMenu>[0]> = {}) {
  const chat = document.createElement("main");
  const bubble = document.createElement("div");
  document.body.append(chat, bubble);
  const props = {
    open: { index: 0, bubble, at: 0, ax: 0 },
    chat,
    mine: true,
    who: "You · now",
    text: "**Where** is it?",
    canEdit: true,
    reading: false as boolean | null,
    onRead: vi.fn(),
    onQuote: vi.fn(),
    onEdit: vi.fn(),
    onSelect: vi.fn(),
    onClose: vi.fn(),
    ...over,
  };
  render(<MessageMenu {...props} />);
  return props;
}

describe("MessageMenu", () => {
  it("shows Copy, Select, Quote, Edit and Read aloud in one row, the message's words above", () => {
    const p = menu();
    expect(screen.getAllByRole("menuitem").map((b) => b.textContent)).toEqual([
      "Copy",
      "Select",
      "Quote",
      "Edit",
      "Listen",
    ]);
    expect(screen.getByText("“Where is it?”")).toBeTruthy();
    fireEvent.click(screen.getByText("Select"));
    expect(p.onSelect).toHaveBeenCalled();
    fireEvent.click(screen.getByText("Quote"));
    expect(p.onQuote).toHaveBeenCalled();
    fireEvent.click(screen.getByText("Edit"));
    expect(p.onEdit).toHaveBeenCalled();
    fireEvent.click(screen.getByText("Listen"));
    expect(p.onRead).toHaveBeenCalled();
  });

  it("leaves Edit off jerv's messages and Read aloud off a chat with no voice", () => {
    menu({ mine: false, canEdit: false, reading: null });
    expect(screen.getAllByRole("menuitem").map((b) => b.textContent)).toEqual([
      "Copy",
      "Select",
      "Quote",
    ]);
  });

  it("keeps Read aloud's full name when the row has room for it", () => {
    menu({ mine: false, canEdit: false });
    expect(screen.getByText("Read aloud")).toBeTruthy();
  });

  it("reads Stop while this message is being read", () => {
    menu({ reading: true });
    expect(screen.getByText("Stop")).toBeTruthy();
  });

  it("closes on a tap outside it, and on Escape", () => {
    const p = menu();
    fireEvent.click(screen.getByLabelText("Close menu"));
    expect(p.onClose).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(p.onClose).toHaveBeenCalledTimes(2);
  });

  it("copies the message's own words, then closes", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn(async () => {});
    Object.assign(navigator, { clipboard: { writeText } });
    const p = menu();
    await act(async () => {
      fireEvent.click(screen.getByText("Copy"));
    });
    expect(writeText).toHaveBeenCalledWith("**Where** is it?");
    expect(screen.getByText("Copied")).toBeTruthy();
    act(() => vi.advanceTimersByTime(800));
    expect(p.onClose).toHaveBeenCalled();
    vi.useRealTimers();
  });
});

describe("the hook lines", () => {
  it("jumps from a hook to the message it names, and marks one that is gone", () => {
    const onJump = vi.fn();
    render(
      <RefHooks
        refs={[
          { kind: "quote", role: "assistant", seq: 2, at: null, excerpt: "the **vet**" },
          { kind: "fix", role: "user", seq: null, at: null, excerpt: "old words" },
        ]}
        targets={[1, -1]}
        onJump={onJump}
      />,
    );
    fireEvent.click(screen.getByText("the vet"));
    expect(onJump).toHaveBeenCalledWith(1);
    expect(screen.getByText("from jerv")).toBeTruthy();
    expect(screen.getByText("corrects your message")).toBeTruthy();
    expect(screen.getByText("old words").closest("button")).toBeNull();
  });

  it("jumps from a backlink down to the message that quoted", () => {
    const onJump = vi.fn();
    render(<Backlinks links={[{ from: 7, kind: "fix", at: null }]} onJump={onJump} />);
    fireEvent.click(screen.getByText("✎ you corrected this"));
    expect(onJump).toHaveBeenCalledWith(7, undefined);
  });

  it("says edited and corrected on one line under the owner's own message", () => {
    const { container } = render(
      <Backlinks links={[{ from: 3, kind: "fix", at: null }]} onJump={() => {}} mine edited />,
    );
    expect(container.querySelector(".msgref-backs.mine")).toBeTruthy();
    expect(screen.getByText(/edited · ✎ you corrected this/)).toBeTruthy();
  });

  it("draws an owner message's quotes inside its bubble", () => {
    const { container } = render(
      <RefHooks
        refs={[{ kind: "quote", role: "assistant", seq: 2, at: null, excerpt: "the vet" }]}
        targets={[1]}
        onJump={() => {}}
        inBubble
      />,
    );
    expect(container.querySelector(".msgref-hooks.in-bubble .msgref.quote")).toBeTruthy();
  });

  it("starts selecting the pressed message, and ends on a tap outside it", () => {
    const bubble = document.createElement("div");
    bubble.textContent = "hello there";
    document.body.append(bubble);
    startSelecting(bubble, 0, 0);
    expect(bubble.hasAttribute("data-selecting")).toBe(true);
    fireEvent.pointerDown(bubble);
    expect(bubble.hasAttribute("data-selecting")).toBe(true);
    fireEvent.pointerDown(document.body);
    expect(bubble.hasAttribute("data-selecting")).toBe(false);
  });

  it("drops a composer reference by its ×", () => {
    const onDrop = vi.fn();
    render(
      <ComposerRefRows
        refs={[
          { kind: "quote", role: "user", text: "mine" },
          { kind: "fix", role: "user", text: "typo" },
        ]}
        onDrop={onDrop}
      />,
    );
    expect(screen.getByText("from you")).toBeTruthy();
    expect(screen.getByText("correcting your message")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Stop correcting that message"));
    expect(onDrop).toHaveBeenCalledWith(1);
  });

  it("draws nothing with no references", () => {
    const { container } = render(<ComposerRefRows refs={[]} onDrop={() => {}} />);
    expect(container.innerHTML).toBe("");
  });
});

describe("InlineEdit", () => {
  it("reruns changed words, and cancels unchanged ones", () => {
    const onSave = vi.fn();
    const onCancel = vi.fn();
    render(<InlineEdit initial="portl" midTurn={false} onCancel={onCancel} onSave={onSave} />);
    const box = screen.getByLabelText("Edit your message");
    fireEvent.click(screen.getByText("Rerun"));
    expect(onCancel).toHaveBeenCalledTimes(1);
    fireEvent.change(box, { target: { value: "portal " } });
    fireEvent.click(screen.getByText("Rerun"));
    expect(onSave).toHaveBeenCalledWith("portal");
    fireEvent.keyDown(box, { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(2);
  });

  it("sends a change while jerv answers", () => {
    render(<InlineEdit initial="a" midTurn onCancel={() => {}} onSave={() => {}} />);
    expect(screen.getByText("Send change")).toBeTruthy();
    expect(screen.getByLabelText("Change while jerv answers")).toBeTruthy();
  });
});
