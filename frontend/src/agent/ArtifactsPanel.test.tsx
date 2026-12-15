import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ArtifactsPanel } from "./ArtifactsPanel";
import { streamingAssistant, userMessage } from "./transcript";

const messages = [
  userMessage("look", [
    { id: "a1", filename: "dog.jpg", media_type: "image/jpeg", size_bytes: 10 },
    { id: "a2", filename: "lab.pdf", media_type: "application/pdf", size_bytes: 10 },
    { id: "a3", filename: "memo.m4a", media_type: "audio/mp4", size_bytes: 10 },
  ]),
  {
    ...streamingAssistant(),
    streaming: false,
    views: [
      {
        view: "generated_image",
        surface: "inline" as const,
        data: { image_id: "g1", prompt: "a fox" },
        refs: [],
      },
      {
        view: "deep_research_report",
        surface: "inline" as const,
        data: { question: "Why foxes?", report_md: "Foxes are **clever**." },
        refs: [],
      },
    ],
  },
];

describe("ArtifactsPanel", () => {
  it("says what collects here when the chat has nothing yet", () => {
    render(<ArtifactsPanel messages={[]} onClose={vi.fn()} />);
    expect(screen.getByText(/Nothing here yet/)).toBeInTheDocument();
  });

  it("mixes every kind on one shelf in the chat's order, newest first", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    expect(screen.getByText("this chat · 5")).toBeInTheDocument();
    // The assistant turn came after the uploads: its report, then its image (a turn's own
    // views newest first too), then the owner's files, latest attached first.
    const order = [...document.querySelectorAll(".art-tile")].map((t) =>
      t.getAttribute("aria-label"),
    );
    expect(order).toEqual([
      "Why foxes? · report · made in this chat",
      "a fox · made in this chat",
      "memo.m4a · audio · you attached",
      "lab.pdf · file · you attached",
      "dog.jpg · you attached",
    ]);
    // What isn't a picture is a square card saying what it is, with no tag over its glyph.
    const memo = screen.getByRole("button", { name: "memo.m4a · audio · you attached" });
    expect(memo.querySelector(".art-card-kind")?.textContent).toBe("audio");
    expect(memo.querySelector(".art-tile-tag")).toBeNull();
    const dog = screen.getByRole("button", { name: "dog.jpg · you attached" });
    expect(dog.querySelector(".art-tile-tag")?.textContent).toBe("yours");
    // A file the panel can't show opens in a new tab, like its chat chip.
    const pdf = screen.getByText("lab.pdf").closest("a");
    expect(pdf).toHaveAttribute("href", "/api/chat-attachments/a2");
    expect(pdf).toHaveAttribute("target", "_blank");
  });

  it("sizes each tile to its own shape, learning an upload's when it loads", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    const dog = screen.getByRole("button", { name: "dog.jpg · you attached" });
    expect(dog.style.flexGrow).toBe("1");
    const img = dog.querySelector("img") as HTMLImageElement;
    Object.defineProperty(img, "naturalWidth", { value: 1600 });
    Object.defineProperty(img, "naturalHeight", { value: 1200 });
    fireEvent.load(img);
    expect(dog.style.flexGrow).toBe(String(1600 / 1200));
  });

  it("tags a rendered page, and names it in the tile's label", () => {
    render(
      <ArtifactsPanel
        messages={[
          {
            ...streamingAssistant(),
            streaming: false,
            views: [
              {
                view: "generated_image",
                surface: "inline" as const,
                data: {
                  image_id: "p1",
                  prompt: "this is fine",
                  provenance: "html",
                  width: 1800,
                  height: 2378,
                },
                refs: [],
              },
            ],
          },
        ]}
        onClose={vi.fn()}
      />,
    );
    const tile = screen.getByRole("button", { name: "this is fine · page · made in this chat" });
    expect(tile.querySelector(".art-tile-tag")?.textContent).toBe("page");
    // Its own shape, held before the picture loads; never a square crop.
    expect(tile.querySelector("img")?.style.aspectRatio).toBe(String(1800 / 2378));
  });

  it("opens a still full-screen", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "a fox · made in this chat" }));
    expect(document.querySelector(".fb-lightbox")).not.toBeNull();
  });

  it("pages the full-screen viewer through the shelf's stills in its order", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    // Newest first: jerv's fox, then the dog photo the owner attached.
    fireEvent.click(screen.getByRole("button", { name: "dog.jpg · you attached" }));
    expect(document.querySelector(".fb-lightbox-count")?.textContent).toBe("2 / 2");
    fireEvent.click(screen.getByRole("button", { name: "Previous image" }));
    expect(document.querySelector(".fb-lightbox-img")).toHaveAttribute(
      "src",
      "/api/images/generated/g1",
    );
  });

  it("keeps the open still put when the chat makes a new one", () => {
    const { rerender } = render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "a fox · made in this chat" }));
    const newer = {
      ...streamingAssistant(),
      streaming: false,
      views: [
        {
          view: "generated_image",
          surface: "inline" as const,
          data: { image_id: "g2", prompt: "a hare" },
          refs: [],
        },
      ],
    };
    rerender(<ArtifactsPanel messages={[...messages, newer]} onClose={vi.fn()} />);
    expect(document.querySelector(".fb-lightbox-img")).toHaveAttribute(
      "src",
      "/api/images/generated/g1",
    );
    expect(document.querySelector(".fb-lightbox-count")?.textContent).toBe("1 / 2");
  });

  it("drops the full-screen viewer when the panel closes under it", () => {
    const { rerender } = render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "a fox · made in this chat" }));
    expect(document.querySelector(".fb-lightbox")).not.toBeNull();
    rerender(<ArtifactsPanel messages={messages} onClose={vi.fn()} shown={false} />);
    expect(document.querySelector(".fb-lightbox")).toBeNull();
  });

  it("opens a report on its own card, and goes back to the shelf", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    fireEvent.click(screen.getByText("Why foxes?"));
    expect(screen.getByLabelText("Why foxes?")).toBeInTheDocument();
    // The report's own registry card, not a copy of it.
    expect(document.querySelector(".art-viewer .tool-view")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Back to artifacts" }));
    expect(screen.getByLabelText("Artifacts")).toBeInTheDocument();
  });

  it("plays an attached recording in the browser's player", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    fireEvent.click(screen.getByText("memo.m4a"));
    expect(document.querySelector("audio")).toHaveAttribute("src", "/api/chat-attachments/a3");
  });

  it("closes back to the chat", () => {
    const onClose = vi.fn();
    render(<ArtifactsPanel messages={messages} onClose={onClose} />);
    fireEvent.click(screen.getByRole("button", { name: "Back to chat" }));
    expect(onClose).toHaveBeenCalled();
  });
});
