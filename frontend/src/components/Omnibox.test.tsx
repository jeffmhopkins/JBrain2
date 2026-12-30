import { readFileSync } from "node:fs";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { SegState } from "../notes/modes";
import { Omnibox, prefillProgress } from "./Omnibox";

interface HarnessProps {
  onSend?: ReturnType<typeof vi.fn>;
  onConversation?: ReturnType<typeof vi.fn>;
}

function Harness({ onSend, onConversation }: HarnessProps) {
  const [seg, setSeg] = useState<SegState>({ row: "main", mode: "entry" });
  return (
    <Omnibox
      seg={seg}
      onSegChange={setSeg}
      onSend={onSend ?? vi.fn()}
      onConversation={onConversation ?? vi.fn()}
      onOpenLauncher={vi.fn()}
    />
  );
}

describe("Omnibox", () => {
  // The floating box is out of the flow, so the scroller only clears it if it knows its
  // height. jsdom lays nothing out, so offsetHeight is stubbed to a known value.
  it("publishes a floating dock's height to its host, and takes it back on unmount", () => {
    const tall = vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(180);
    const { container, unmount } = render(
      <div className="host">
        <Omnibox
          floating
          seg={{ row: "main", mode: "entry" }}
          onSegChange={vi.fn()}
          onSend={vi.fn()}
          onConversation={vi.fn()}
          onOpenLauncher={vi.fn()}
        />
      </div>,
    );
    const host = container.querySelector<HTMLElement>(".host");
    expect(container.querySelector(".dock.dock-float")).not.toBeNull();
    expect(host?.style.getPropertyValue("--dock-h")).toBe("180px");
    unmount();
    expect(host?.style.getPropertyValue("--dock-h")).toBe("");
    tall.mockRestore();
  });

  it("stays in the flow and publishes nothing unless asked to float", () => {
    const { container } = render(
      <div className="host">
        <Harness />
      </div>,
    );
    expect(container.querySelector(".dock-float")).toBeNull();
    expect(container.querySelector<HTMLElement>(".host")?.style.getPropertyValue("--dock-h")).toBe(
      "",
    );
  });

  it("seeds the composer from a draft handoff and consumes it", () => {
    const onConsumeDraft = vi.fn();
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        draft="reschedule my dentist to "
        onConsumeDraft={onConsumeDraft}
      />,
    );
    expect(screen.getByDisplayValue(/reschedule my dentist to/)).toBeInTheDocument();
    expect(onConsumeDraft).toHaveBeenCalled();
  });

  // R3f's fifth review, finding 5. The seam has two writers — a calendar handoff and the
  // typed half of a note-thread send that reached nothing — and the second fires while the
  // box is LIVE (the composer is never disabled during a turn, only send becomes Stop). An
  // unconditional `setText` therefore deleted whatever the owner had typed while waiting.
  it("seeds ABOVE what is already typed rather than over it", () => {
    const onConsumeDraft = vi.fn();
    const { rerender } = render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        onConsumeDraft={onConsumeDraft}
      />,
    );
    const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "a new thought" } });
    rerender(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        draft="the words that never left"
        onConsumeDraft={onConsumeDraft}
      />,
    );
    expect(box.value).toBe("the words that never left\n\na new thought");
  });

  it("shows the appointment pill and clears it on tap", () => {
    const onClearApptRef = vi.fn();
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        apptRef={{ id: "A1", title: "Dentist" }}
        onClearApptRef={onClearApptRef}
      />,
    );
    const pill = screen.getByRole("button", { name: "Remove appointment Dentist" });
    expect(pill).toHaveTextContent("Dentist");
    fireEvent.click(pill);
    expect(onClearApptRef).toHaveBeenCalled();
  });

  it("morphs the segment row when active Entry is tapped, and back", () => {
    render(<Harness />);
    expect(screen.getByRole("tab", { name: "Research" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    expect(screen.getByRole("tab", { name: "Medical" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Financial" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Research" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    expect(screen.getByRole("tab", { name: "Brain" })).toBeInTheDocument();
  });

  it("shows the destination row only for Medical/Financial and sends the domain", () => {
    const onSend = vi.fn();
    render(<Harness onSend={onSend} />);
    expect(screen.queryByLabelText("Destination")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    fireEvent.click(screen.getByRole("tab", { name: "Medical" }));
    expect(screen.getByText("notes/medical/")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Destination"), { target: { value: "Labs" } });

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "BP 118/76" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledWith({
      domain: "health",
      destination: "Labs",
      body: "BP 118/76",
      files: [],
    });
  });

  it("reports a committed horizontal swipe so the home screen can shuttle panels", () => {
    const onLateralSwipe = vi.fn();
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        onLateralSwipe={onLateralSwipe}
      />,
    );
    // Gestures initiate from the segment row only, not the whole box.
    const box = document.querySelector(".omnibox .seg-row") as Element;

    // A rightward drag past the commit threshold reports a positive dx.
    fireEvent.touchStart(box, { touches: [{ clientX: 30, clientY: 40 }] });
    fireEvent.touchEnd(box, { changedTouches: [{ clientX: 130, clientY: 44 }] });
    expect(onLateralSwipe).toHaveBeenCalledTimes(1);
    expect(onLateralSwipe.mock.calls[0]?.[0]).toBeGreaterThan(0);

    // A leftward drag reports a negative dx.
    fireEvent.touchStart(box, { touches: [{ clientX: 200, clientY: 40 }] });
    fireEvent.touchEnd(box, { changedTouches: [{ clientX: 90, clientY: 44 }] });
    expect(onLateralSwipe).toHaveBeenCalledTimes(2);
    expect(onLateralSwipe.mock.calls[1]?.[0]).toBeLessThan(0);

    // A short travel (a tap) leaves the panels be.
    fireEvent.touchStart(box, { touches: [{ clientX: 100, clientY: 40 }] });
    fireEvent.touchEnd(box, { changedTouches: [{ clientX: 110, clientY: 41 }] });
    expect(onLateralSwipe).toHaveBeenCalledTimes(2);
  });

  it("hands conversational sends off with the typed body instead of saving", () => {
    const onSend = vi.fn();
    const onConversation = vi.fn();
    render(<Harness onSend={onSend} onConversation={onConversation} />);
    fireEvent.click(screen.getByRole("tab", { name: "Research" }));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "what did I note?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onConversation).toHaveBeenCalledWith("what did I note?", []);
    expect(onSend).not.toHaveBeenCalled();
  });

  it("hides the chat paperclip when attach is off (no stand-in hint)", () => {
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        attachEnabled={false}
      />,
    );
    expect(screen.queryByRole("button", { name: "Attach files" })).not.toBeInTheDocument();
  });

  it("always shows the paperclip for capture modes (note attachments, not chat)", () => {
    render(
      <Omnibox
        seg={{ row: "main", mode: "entry" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        // Even with attach off, a capture mode keeps its paperclip — HomeScreen
        // only turns it off for a vision-less conversation mode.
        attachEnabled
      />,
    );
    expect(screen.getByRole("button", { name: "Attach files" })).toBeInTheDocument();
  });

  describe("a big paste", () => {
    const big = Array.from({ length: 40 }, (_, i) => `line ${i}`).join("\n");
    const paste = (text: string) =>
      fireEvent.paste(screen.getByLabelText("Composer"), {
        clipboardData: { getData: (t: string) => (t === "text/plain" ? text : "") },
      });

    it("asks, and attaches it as a text file that rides the send", async () => {
      const onConversation = vi.fn(() => Promise.resolve(true));
      render(
        <Omnibox
          seg={{ row: "main", mode: "research" }}
          onSegChange={vi.fn()}
          onSend={vi.fn()}
          onConversation={onConversation}
          onOpenLauncher={vi.fn()}
        />,
      );
      paste(big);
      expect(screen.getByText("Attach this paste as a text file?")).toBeInTheDocument();
      expect(screen.getByText(/40 lines/)).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Attach as file" }));
      expect(screen.getByLabelText("Composer")).toHaveValue("");
      expect(screen.getByRole("button", { name: "Remove Pasted text.txt" })).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Send" }));
      const [, sent] = onConversation.mock.calls[0] as unknown as [string, File[]];
      expect(sent).toHaveLength(1);
      expect(sent[0]?.type).toBe("text/plain");
      expect(await readText(sent[0] as File)).toBe(big);
    });

    const research = () =>
      render(
        <Omnibox
          seg={{ row: "main", mode: "research" }}
          onSegChange={vi.fn()}
          onSend={vi.fn()}
          onConversation={vi.fn()}
          onOpenLauncher={vi.fn()}
        />,
      );

    it("names a second pasted file apart from the first", () => {
      research();
      paste(big);
      fireEvent.click(screen.getByRole("button", { name: "Attach as file" }));
      paste(big);
      fireEvent.click(screen.getByRole("button", { name: "Attach as file" }));
      expect(screen.getByRole("button", { name: "Remove Pasted text 2.txt" })).toBeInTheDocument();
    });

    it("can still go in as text, at the caret", () => {
      research();
      const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
      fireEvent.change(box, { target: { value: "before after" } });
      box.setSelectionRange(7, 7);
      paste(big);
      fireEvent.click(screen.getByRole("button", { name: "Paste as text" }));
      expect(box.value).toBe(`before ${big}after`);
      expect(screen.queryByText("Attach this paste as a text file?")).not.toBeInTheDocument();
      expect(box).toHaveFocus();
    });

    it("pastes where the caret is now if the box changed while it asked", () => {
      research();
      const box = screen.getByLabelText("Composer") as HTMLTextAreaElement;
      fireEvent.change(box, { target: { value: "abc" } });
      box.setSelectionRange(1, 1);
      paste(big);
      // Words that came in meanwhile (dictation, say) move the old caret out of true.
      fireEvent.change(box, { target: { value: "abc def" } });
      box.setSelectionRange(7, 7);
      fireEvent.click(screen.getByRole("button", { name: "Paste as text" }));
      expect(box.value).toBe(`abc def${big}`);
    });

    it("leaves a short paste, a capture note, or a box with no paperclip to the browser", () => {
      const { unmount } = research();
      paste("just a line");
      expect(screen.queryByText("Attach this paste as a text file?")).not.toBeInTheDocument();
      unmount();
      // In Entry the paste is the note itself, and a note needs words to save.
      const entry = render(<Harness />);
      paste(big);
      expect(screen.queryByText("Attach this paste as a text file?")).not.toBeInTheDocument();
      entry.unmount();
      render(
        <Omnibox
          seg={{ row: "main", mode: "fullbrain" }}
          onSegChange={vi.fn()}
          onSend={vi.fn()}
          onConversation={vi.fn()}
          onOpenLauncher={vi.fn()}
          attachEnabled={false}
        />,
      );
      paste(big);
      expect(screen.queryByText("Attach this paste as a text file?")).not.toBeInTheDocument();
    });
  });

  it("forwards staged files on a conversational send, then clears them", async () => {
    const onConversation = vi.fn(() => Promise.resolve(true));
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={onConversation}
        onOpenLauncher={vi.fn()}
      />,
    );
    const file = new File(["hi"], "scan.png", { type: "image/png" });
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [file] } });
    // The staged chip shows before the send.
    expect(screen.getByRole("button", { name: "Remove scan.png" })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "read this" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(onConversation).toHaveBeenCalledWith("read this", [file]);
    // A confirmed send clears the staged chip.
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Remove scan.png" })).not.toBeInTheDocument(),
    );
  });

  it("keeps staged files when the conversational send reports a failure", async () => {
    const onConversation = vi.fn(() => Promise.resolve(false));
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={onConversation}
        onOpenLauncher={vi.fn()}
      />,
    );
    const file = new File(["hi"], "doc.pdf", { type: "application/pdf" });
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "read this" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    // An upload failure keeps BOTH the file staged AND the typed text so the
    // owner can retry without re-typing.
    await waitFor(() => expect(onConversation).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Remove doc.pdf" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText("Composer")).toHaveValue("read this"));
  });

  it("clears the typed text immediately on a conversational send, before it confirms", () => {
    // The send's confirmation is still pending (the model hasn't started streaming) —
    // the box must clear at once so the just-sent message doesn't sit there beside its
    // own transcript bubble until the reply begins.
    let settle: (ok: boolean) => void = () => {};
    const onConversation = vi.fn(
      () =>
        new Promise<boolean>((r) => {
          settle = r;
        }),
    );
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={onConversation}
        onOpenLauncher={vi.fn()}
      />,
    );
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "hello brain" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    // Cleared synchronously — no waiting on the pending promise.
    expect(screen.getByLabelText("Composer")).toHaveValue("");
    act(() => settle(true));
  });

  it("restores the typed text when a conversational send fails, unless a new one was typed", async () => {
    // A failure (e.g. no scope yet, or an aborted upload) brings the text back so the
    // owner can retry without re-typing.
    const onConversation = vi.fn(() => Promise.resolve(false));
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={onConversation}
        onOpenLauncher={vi.fn()}
      />,
    );
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "retry me" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getByLabelText("Composer")).toHaveValue("retry me"));
  });

  it("turns the send button into Stop while a turn streams, and aborts on tap", () => {
    const onStop = vi.fn();
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        busy
        onStop={onStop}
      />,
    );
    // While busy the Send button is gone and a Stop button stands in its place.
    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();
    const stop = screen.getByRole("button", { name: "Stop generating" });
    expect(stop).not.toBeDisabled();
    fireEvent.click(stop);
    expect(onStop).toHaveBeenCalledTimes(1);
  });

  it("turns Stop into Send once words are typed mid-turn, and sends them to the turn", async () => {
    const onStop = vi.fn();
    const onMidTurn = vi.fn(async () => true);
    const onConversation = vi.fn();
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={onConversation}
        onOpenLauncher={vi.fn()}
        busy
        onStop={onStop}
        onMidTurn={onMidTurn}
      />,
    );
    expect(screen.getByRole("button", { name: "Stop generating" })).toBeInTheDocument();
    const box = screen.getByLabelText("Composer");
    fireEvent.change(box, { target: { value: "skip Estero" } });
    expect(screen.queryByRole("button", { name: "Stop generating" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send to jerv now" }));
    expect(onMidTurn).toHaveBeenCalledWith("skip Estero", []);
    expect(onConversation).not.toHaveBeenCalled();
    // The box empties, so Stop is back.
    expect(box).toHaveValue("");
    expect(await screen.findByRole("button", { name: "Stop generating" })).toBeInTheDocument();
    // Clearing typed words brings Stop back too.
    fireEvent.change(box, { target: { value: "x" } });
    fireEvent.change(box, { target: { value: "" } });
    expect(screen.getByRole("button", { name: "Stop generating" })).toBeInTheDocument();
  });

  it("queues mid-turn words the turn could not take, to send once it ends", async () => {
    const onMidTurn = vi.fn(async () => false);
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        busy
        onStop={vi.fn()}
        onMidTurn={onMidTurn}
      />,
    );
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "too late" } });
    fireEvent.click(screen.getByRole("button", { name: "Send to jerv now" }));
    await waitFor(() => expect(screen.getByLabelText("Composer")).toHaveValue("too late"));
    expect(screen.getByText("Queued · sends when jerv finishes")).toBeInTheDocument();
  });

  // A plan step, a reminder's turn and the coder take no mid-turn message: typed words there
  // still get Send — never Stop, which ended a plan step and its three helpers (2026-12-24).
  it("gives typed words Send, not Stop, on a turn that takes no message, and queues them", async () => {
    const onStop = vi.fn();
    const onConversation = vi.fn(async () => true);
    const view = (busy: boolean) => (
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={onConversation}
        onOpenLauncher={vi.fn()}
        busy={busy}
        onStop={onStop}
      />
    );
    const { rerender } = render(view(true));
    expect(screen.getByRole("button", { name: "Stop generating" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "check on them" } });
    expect(screen.queryByRole("button", { name: "Stop generating" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send when jerv finishes" }));
    expect(onStop).not.toHaveBeenCalled();
    expect(onConversation).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Composer")).toHaveValue("check on them");
    expect(screen.getByText("Queued · sends when jerv finishes")).toBeInTheDocument();
    // The turn ends: the queued words go as the next turn.
    rerender(view(false));
    await waitFor(() => expect(onConversation).toHaveBeenCalledWith("check on them", []));
    expect(onStop).not.toHaveBeenCalled();
  });

  it("sends staged files to jerv mid-turn with the words, not Stop", async () => {
    const onStop = vi.fn();
    const onMidTurn = vi.fn(async () => true);
    const { container } = render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        busy
        onStop={onStop}
        onMidTurn={onMidTurn}
      />,
    );
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(["x"], "a.png", { type: "image/png" });
    fireEvent.change(input, { target: { files: [file] } });
    // Files alone are a message too.
    expect(screen.queryByRole("button", { name: "Stop generating" })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "this fade" } });
    fireEvent.click(screen.getByRole("button", { name: "Send to jerv now" }));
    expect(onStop).not.toHaveBeenCalled();
    expect(onMidTurn).toHaveBeenCalledWith("this fade", [file]);
    expect(screen.queryByRole("button", { name: "Remove a.png" })).not.toBeInTheDocument();
  });

  it("puts a mid-turn message's files back when it could not go, and queues it", async () => {
    const { container } = render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        busy
        onStop={vi.fn()}
        onMidTurn={vi.fn(async () => false)}
      />,
    );
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(["x"], "a.png", { type: "image/png" })] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send to jerv now" }));
    expect(await screen.findByRole("button", { name: "Remove a.png" })).toBeInTheDocument();
    expect(screen.getByText("Queued · sends when jerv finishes")).toBeInTheDocument();
  });

  it("stages files a Stop handed back, with their words", () => {
    const file = new File(["x"], "back.png", { type: "image/png" });
    const onConsumeDraft = vi.fn();
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        draftFiles={[file]}
        onConsumeDraft={onConsumeDraft}
      />,
    );
    expect(screen.getByRole("button", { name: "Remove back.png" })).toBeInTheDocument();
    expect(onConsumeDraft).toHaveBeenCalled();
  });

  it("holds Stop off for a beat after a mid-turn send empties the box", () => {
    vi.useFakeTimers();
    try {
      const onStop = vi.fn();
      render(
        <Omnibox
          seg={{ row: "main", mode: "fullbrain" }}
          onSegChange={vi.fn()}
          onSend={vi.fn()}
          onConversation={vi.fn()}
          onOpenLauncher={vi.fn()}
          busy
          onStop={onStop}
          onMidTurn={vi.fn(async () => true)}
        />,
      );
      const stop = () => screen.getByRole("button", { name: "Stop generating" });
      expect(stop()).not.toBeDisabled();
      fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go on" } });
      fireEvent.click(screen.getByRole("button", { name: "Send to jerv now" }));
      // A second tap of the same press lands on a Stop that does nothing yet.
      expect(stop()).toBeDisabled();
      fireEvent.click(stop());
      expect(onStop).not.toHaveBeenCalled();
      act(() => {
        vi.advanceTimersByTime(1000);
      });
      expect(stop()).not.toBeDisabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not leave Stop dead when the turn ends while it settles", () => {
    vi.useFakeTimers();
    try {
      const view = (busy: boolean) => (
        <Omnibox
          seg={{ row: "main", mode: "fullbrain" }}
          onSegChange={vi.fn()}
          onSend={vi.fn()}
          onConversation={vi.fn()}
          onOpenLauncher={vi.fn()}
          busy={busy}
          onStop={vi.fn()}
          onMidTurn={vi.fn(async () => true)}
        />
      );
      const { rerender } = render(view(true));
      fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "go on" } });
      fireEvent.click(screen.getByRole("button", { name: "Send to jerv now" }));
      // The step ends inside the beat, and the next one starts on its own.
      rerender(view(false));
      rerender(view(true));
      expect(screen.getByRole("button", { name: "Stop generating" })).not.toBeDisabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("drops a queued send when another chat opens", () => {
    const onConversation = vi.fn(async () => true);
    const view = (busy: boolean, chat: string) => (
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={onConversation}
        onOpenLauncher={vi.fn()}
        busy={busy}
        onStop={vi.fn()}
        contextSessionId={chat}
      />
    );
    const { rerender } = render(view(true, "a"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "later" } });
    fireEvent.click(screen.getByRole("button", { name: "Send when jerv finishes" }));
    rerender(view(false, "b"));
    expect(onConversation).not.toHaveBeenCalled();
  });

  it("renders the live context-usage meter from the usage prop", () => {
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        contextUsage={{ used: 8192, base: 4096, window: 32768 }}
      />,
    );
    // 8192 / 32768 = 25%; the bar fills to match and the label reads compactly, in binary k.
    const meter = screen.getByRole("button", {
      name: /Context used: 8192 of 32768 tokens \(25%\) — 4096 carried, 4096 this turn/,
    });
    expect(meter).toHaveTextContent("8k/32k · 25%");
    // No chat to read: a plain readout that promises no sheet.
    expect(meter).not.toHaveAttribute("aria-haspopup");
    // Two-tone: the peak reaches 25%, the solid carried floor (4096) to 13%.
    expect(meter.querySelector(".ctx-fill-peak")).toHaveStyle({ width: "25%" });
    expect(meter.querySelector(".ctx-fill-base")).toHaveStyle({ width: "13%" });
  });

  it("reads a power-of-two window in binary k, as the Context sheet does", () => {
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        contextUsage={{ used: 112_000, base: 112_000, window: 1_048_576 }}
      />,
    );
    // 112,000 is 109k in the sheet's binary k; decimal read it as 112k beside the sheet's 109k.
    expect(screen.getByRole("button", { name: /Context used/ })).toHaveTextContent("109k/1M · 11%");
  });

  it("keeps a cloud window in decimal k, though it is a multiple of 1024", () => {
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        contextUsage={{ used: 64_000, base: 64_000, window: 128_000 }}
      />,
    );
    expect(screen.getByRole("button", { name: /Context used/ })).toHaveTextContent(
      "64k/128k · 50%",
    );
  });

  it("opens the Context sheet when the meter is tapped", async () => {
    const load = vi.spyOn(api, "sessionContext").mockResolvedValue({
      model: { label: "Qwen4", engine: "Gufo", reasoning_effort: "high" },
      pool: null,
    });
    const box = (id: string) => (
      <Omnibox
        seg={{ row: "main", mode: "research" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        contextUsage={{ used: 40000, base: 30000, window: 1_000_000 }}
        contextSessionId={id}
      />
    );
    const { rerender } = render(box("sess-1"));
    expect(screen.queryByRole("dialog", { name: "Context" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Context used/ }));
    expect(screen.getByRole("dialog", { name: "Context" })).toBeInTheDocument();
    await waitFor(() => expect(load).toHaveBeenCalledWith("sess-1"));
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog", { name: "Context" })).not.toBeInTheDocument();
    // Switching chats closes an open sheet rather than carrying it over.
    fireEvent.click(screen.getByRole("button", { name: /Context used/ }));
    rerender(box("sess-2"));
    expect(screen.queryByRole("dialog", { name: "Context" })).not.toBeInTheDocument();
    load.mockRestore();
  });

  it("warms the context meter toward warning as the window fills", () => {
    const { rerender } = render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        contextUsage={{ used: 30000, base: 1000, window: 32768 }}
      />,
    );
    // ~92% → the high/over-budget register.
    expect(document.querySelector(".ctx-meter.ctx-high")).toBeInTheDocument();

    rerender(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        contextUsage={{ used: 25000, base: 1000, window: 32768 }}
      />,
    );
    // ~76% → the mid register, not yet high.
    expect(document.querySelector(".ctx-meter.ctx-mid")).toBeInTheDocument();
    expect(document.querySelector(".ctx-meter.ctx-high")).not.toBeInTheDocument();
  });

  it("turns the meter into the chat's prompt read while the box reads it", () => {
    const box = (prefill: Parameters<typeof Omnibox>[0]["prefill"]) => (
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        contextUsage={{ used: 489_472, base: 300_000, window: 1_048_576 }}
        prefill={prefill}
      />
    );
    const read = {
      model: "qwen4",
      at_ms: 0,
      percent: 0.9,
      kind: "prefill" as const,
      prompt_tokens: 489_472,
      cached_tokens: 317_440,
      read_tokens: 317_440 + 60_416,
    };
    const { rerender } = render(box(read));
    // Counts of the new part only (binary k on a 1M window), and no "Reading" word.
    expect(document.querySelector(".ctx-meter.ctx-prefill")).toBeInTheDocument();
    expect(screen.getByText("59k/168k · 35%")).toBeInTheDocument();
    expect(screen.queryByText(/Reading/)).not.toBeInTheDocument();
    expect(document.querySelector<HTMLElement>(".ctx-fill-read")?.style.width).toBe("35%");

    // A read the engine sends no counts for: the box's own fraction, alone.
    rerender(box({ ...read, prompt_tokens: null, cached_tokens: null, read_tokens: null }));
    expect(screen.getByText("90%")).toBeInTheDocument();

    // A model load is not this chat's read: the plain meter stays.
    rerender(box({ ...read, kind: "model_load" }));
    expect(document.querySelector(".ctx-prefill")).not.toBeInTheDocument();
    expect(screen.getByText("478k/1M · 47%")).toBeInTheDocument();

    // The read ends (first token): back to the window's fill.
    rerender(box(null));
    expect(document.querySelector(".ctx-prefill")).not.toBeInTheDocument();
  });

  it("reads a prefill's progress from its counts, else its fraction", () => {
    const base = { model: "m", at_ms: 0, kind: "prefill" as const };
    expect(
      prefillProgress({
        ...base,
        percent: 0.99,
        prompt_tokens: 1000,
        cached_tokens: 800,
        read_tokens: 850,
      }),
    ).toEqual({ frac: 0.25, read: 50, total: 200 });
    // Nothing new to read (all cached) falls back to the fraction, clamped.
    expect(
      prefillProgress({
        ...base,
        percent: 1.4,
        prompt_tokens: 800,
        cached_tokens: 800,
        read_tokens: 800,
      }),
    ).toEqual({ frac: 1, read: null, total: null });
    // A count past the prompt is held to it.
    expect(
      prefillProgress({
        ...base,
        percent: null,
        prompt_tokens: 1000,
        cached_tokens: 0,
        read_tokens: 2000,
      }),
    ).toEqual({ frac: 1, read: 1000, total: 1000 });
    expect(prefillProgress({ ...base, percent: null })).toEqual({
      frac: null,
      read: null,
      total: null,
    });
  });

  it("allows a files-only conversational send (caption optional)", () => {
    const onConversation = vi.fn(() => Promise.resolve(true));
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={onConversation}
        onOpenLauncher={vi.fn()}
      />,
    );
    const file = new File(["hi"], "scan.png", { type: "image/png" });
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [file] } });
    // No caption typed — Send is enabled because a file is staged.
    const sendBtn = screen.getByRole("button", { name: "Send" });
    expect(sendBtn).not.toBeDisabled();
    fireEvent.click(sendBtn);
    expect(onConversation).toHaveBeenCalledWith("", [file]);
  });

  it("opens the model sheet on a long-press of a conversation tab, swallowing the tap", () => {
    vi.useFakeTimers();
    try {
      const onLongPressTab = vi.fn();
      const onSegChange = vi.fn();
      render(
        <Omnibox
          seg={{ row: "main", mode: "research" }}
          onSegChange={onSegChange}
          onSend={vi.fn()}
          onConversation={vi.fn()}
          onOpenLauncher={vi.fn()}
          onLongPressTab={onLongPressTab}
        />,
      );
      const research = screen.getByRole("tab", { name: "Research" });
      fireEvent.pointerDown(research, { clientX: 10, clientY: 10 });
      act(() => vi.advanceTimersByTime(500));
      expect(onLongPressTab).toHaveBeenCalledWith("research");
      // The release + click that follows a long press must NOT also flip the tab.
      fireEvent.pointerUp(research);
      fireEvent.click(research);
      expect(onSegChange).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("holds Entry into its long press without the trailing tap toggling the row", () => {
    vi.useFakeTimers();
    try {
      const onLongPressTab = vi.fn();
      const onSegChange = vi.fn();
      render(
        <Omnibox
          seg={{ row: "main", mode: "entry" }}
          onSegChange={onSegChange}
          onSend={vi.fn()}
          onConversation={vi.fn()}
          onOpenLauncher={vi.fn()}
          onLongPressTab={onLongPressTab}
        />,
      );
      const entry = screen.getByRole("tab", { name: "Entry" });
      fireEvent.pointerDown(entry, { clientX: 10, clientY: 10 });
      act(() => vi.advanceTimersByTime(500));
      expect(onLongPressTab).toHaveBeenCalledWith("entry");
      fireEvent.pointerUp(entry);
      fireEvent.click(entry);
      expect(onSegChange).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not fire on a quick tap (release before the hold) and still switches tabs", () => {
    vi.useFakeTimers();
    try {
      const onLongPressTab = vi.fn();
      const onSegChange = vi.fn();
      render(
        <Omnibox
          seg={{ row: "main", mode: "research" }}
          onSegChange={onSegChange}
          onSend={vi.fn()}
          onConversation={vi.fn()}
          onOpenLauncher={vi.fn()}
          onLongPressTab={onLongPressTab}
        />,
      );
      const brain = screen.getByRole("tab", { name: "Brain" });
      // Press and release well before the hold threshold — a tap, not a long press.
      fireEvent.pointerDown(brain, { clientX: 10, clientY: 10 });
      act(() => vi.advanceTimersByTime(100));
      fireEvent.pointerUp(brain);
      act(() => vi.advanceTimersByTime(500));
      expect(onLongPressTab).not.toHaveBeenCalled();
      // The tap still selects the tab (no long press swallowed it).
      fireEvent.click(brain);
      expect(onSegChange).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("right-clicks a main-row tab into the panel, but leaves Medical and Financial alone", () => {
    const onLongPressTab = vi.fn();
    const { rerender } = render(
      <Omnibox
        seg={{ row: "main", mode: "research" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        onLongPressTab={onLongPressTab}
      />,
    );
    fireEvent.contextMenu(screen.getByRole("tab", { name: "Research" }));
    expect(onLongPressTab).toHaveBeenCalledWith("research");

    fireEvent.contextMenu(screen.getByRole("tab", { name: "Entry" }));
    expect(onLongPressTab).toHaveBeenLastCalledWith("entry");
    fireEvent.contextMenu(screen.getByRole("tab", { name: "Brain" }));
    expect(onLongPressTab).toHaveBeenLastCalledWith("fullbrain");

    onLongPressTab.mockClear();
    rerender(
      <Omnibox
        seg={{ row: "sub", mode: "entry" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        onLongPressTab={onLongPressTab}
      />,
    );
    // Still swallowed: the browser's menu on a tab was the long-press selection's sibling.
    expect(fireEvent.contextMenu(screen.getByRole("tab", { name: "Medical" }))).toBe(false);
    expect(fireEvent.contextMenu(screen.getByRole("tab", { name: "Financial" }))).toBe(false);
    expect(onLongPressTab).not.toHaveBeenCalled();
  });

  it("clears a selection the hold started when the long press opens the sheet", () => {
    vi.useFakeTimers();
    try {
      const host = document.createElement("p");
      host.textContent = "Research";
      document.body.append(host);
      render(
        <Omnibox
          seg={{ row: "main", mode: "research" }}
          onSegChange={vi.fn()}
          onSend={vi.fn()}
          onConversation={vi.fn()}
          onOpenLauncher={vi.fn()}
          onLongPressTab={vi.fn()}
        />,
      );
      window.getSelection()?.selectAllChildren(host);
      fireEvent.pointerDown(screen.getByRole("tab", { name: "Research" }));
      act(() => vi.advanceTimersByTime(1000));
      expect(window.getSelection()?.isCollapsed ?? true).toBe(true);
      host.remove();
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps the tabs' labels unselectable", () => {
    // jsdom lays nothing out, so this reads the rule from the stylesheet.
    const css = readFileSync("src/styles.css", "utf8");
    const at = css.indexOf("\n.seg {");
    expect(css.slice(at, css.indexOf("}", at))).toMatch(/\n\s*user-select: none;/);
  });

  it("shows the conversation model chip when a pick is active", () => {
    render(
      <Omnibox
        seg={{ row: "main", mode: "research" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        modelLabel="GPT-OSS 120B"
      />,
    );
    expect(screen.getByText("GPT-OSS 120B")).toBeInTheDocument();
  });

  it("shows the plan pill with the derived state, and taps open the plan popover", () => {
    const onPlanPillTap = vi.fn();
    render(
      <Omnibox
        seg={{ row: "main", mode: "research" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        planStatus="complete"
        onPlanPillTap={onPlanPillTap}
      />,
    );
    // The pill reads the LIVE derived state ("complete") — not stuck on "working to plan" —
    // and is a button that opens the popover.
    const pill = screen.getByRole("button", { name: /plan complete/i });
    fireEvent.click(pill);
    expect(onPlanPillTap).toHaveBeenCalled();
  });

  it("renders the plan pill as a plain chip (no button) when it isn't tappable", () => {
    render(
      <Omnibox
        seg={{ row: "main", mode: "research" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={vi.fn()}
        onOpenLauncher={vi.fn()}
        planStatus="in_work"
      />,
    );
    expect(screen.getByText("working to plan")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /working to plan/i })).not.toBeInTheDocument();
  });
});

// The composer's half of AGENT_INGEST_REWRITE §3b I7: the omnibox send is the ONE submit
// in the app, inside a thread as everywhere else, and the carry strip says what rides it.
describe("the carry strip", () => {
  function thread(carry: { answered: number; total: number } | null) {
    const onConversation = vi.fn();
    render(
      <Omnibox
        seg={{ row: "main", mode: "fullbrain" }}
        onSegChange={vi.fn()}
        onSend={vi.fn()}
        onConversation={onConversation}
        onOpenLauncher={vi.fn()}
        carry={carry}
      />,
    );
    return onConversation;
  }

  it("says how many answers ride the next send", () => {
    thread({ answered: 2, total: 3 });
    expect(screen.getByText(/rides with your next send/)).toBeInTheDocument();
    expect(screen.getByText("2 of 3")).toBeInTheDocument();
  });

  it("points at the block while nothing is answered", () => {
    thread({ answered: 0, total: 3 });
    expect(screen.getByText(/answer above, or just reply/)).toBeInTheDocument();
  });

  it("makes send live on an empty box — an answers-only reply is a real turn", () => {
    const onConversation = thread({ answered: 1, total: 3 });
    const send = screen.getByRole("button", { name: "Send" });
    expect(send).not.toBeDisabled();
    fireEvent.click(send);
    expect(onConversation).toHaveBeenCalledWith("", []);
  });

  it("leaves send dead with an empty box and nothing answered", () => {
    thread({ answered: 0, total: 3 });
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  // The mock hides the mode row inside a thread. Rejected: it is the app's primary
  // navigation and the only way back to capture.
  it("keeps the mode row inside a thread", () => {
    thread({ answered: 1, total: 3 });
    expect(screen.getByRole("tab", { name: /Entry/ })).toBeInTheDocument();
  });

  it("is absent outside a note thread", () => {
    thread(null);
    expect(screen.queryByText(/rides with your next send/)).not.toBeInTheDocument();
  });
});

// jsdom's File has no text(); FileReader it does have.
function readText(f: File): Promise<string> {
  return new Promise((resolve) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.readAsText(f);
  });
}
