import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MidTurnNotes } from "./MidTurnNotes";

describe("MidTurnNotes", () => {
  it("shows a waiting message dashed with a clock, and a read one with when jerv read it", () => {
    const { container } = render(
      <MidTurnNotes
        notes={[
          {
            id: "a",
            text: "skip Estero",
            sentAt: 0,
            readAt: new Date(2026, 11, 21, 14, 41).getTime(),
          },
          { id: "b", text: "and pets", sentAt: 0 },
        ]}
      />,
    );
    const [read, waiting] = Array.from(container.querySelectorAll(".bubble.me.midturn"));
    expect(read).not.toHaveClass("waiting");
    expect(read).toHaveTextContent(/skip Estero.*Read by jerv · 2:41/);
    expect(waiting).toHaveClass("waiting");
    expect(screen.getByText("Sent · jerv reads it after this step")).toBeInTheDocument();
  });
});
