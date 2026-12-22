import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { type TaskAttachment, api } from "../api/client";
import { TaskAttachmentsFlow, attachmentsSummary } from "./TaskAttachments";

function att(over: Partial<TaskAttachment> = {}): TaskAttachment {
  return {
    id: "a1",
    name: "How to make the video",
    note: "",
    read_at_start: false,
    filename: "howto.md",
    media_type: "text/markdown",
    size_bytes: 2048,
    is_text: true,
    source: { from: "upload" },
    created_at: "2026-12-20T10:00:00Z",
    updated_at: "2026-12-20T10:00:00Z",
    ...over,
  };
}

function Harness({ start }: { start: TaskAttachment[] }) {
  const [items, setItems] = useState(start);
  return (
    <>
      <span data-testid="summary">{attachmentsSummary(items)}</span>
      <TaskAttachmentsFlow
        taskId="t1"
        items={items}
        onItems={(change) => setItems(change)}
        onClose={vi.fn()}
      />
    </>
  );
}

describe("attachmentsSummary", () => {
  it("says none, a count, and how many are read at the start", () => {
    expect(attachmentsSummary(null)).toBe("…");
    expect(attachmentsSummary([])).toBe("None");
    expect(attachmentsSummary([att(), att({ id: "a2" })])).toBe("2");
    expect(attachmentsSummary([att({ read_at_start: true }), att({ id: "a2" })])).toBe(
      "2 · 1 read at start",
    );
  });
});

describe("TaskAttachmentsFlow", () => {
  it("saves one attachment's name, note and when it's read", async () => {
    const update = vi
      .spyOn(api, "updateTaskAttachment")
      .mockImplementation(async (_t, _a, body) => att({ ...body }));
    render(<Harness start={[att()]} />);
    fireEvent.click(screen.getByRole("button", { name: /How to make the video/ }));
    fireEvent.change(screen.getByLabelText("Note for Jerv"), { target: { value: "In order." } });
    fireEvent.click(screen.getByRole("button", { name: "Read at start" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(update).toHaveBeenCalled());
    expect(update.mock.calls[0]?.[2]).toEqual({
      name: "How to make the video",
      note: "In order.",
      read_at_start: true,
    });
    await waitFor(() => expect(screen.getByTestId("summary")).toHaveTextContent("1 · 1 read"));
  });

  it("won't mark a picture to be read at the start", () => {
    render(
      <Harness start={[att({ media_type: "image/png", is_text: false, filename: "a.png" })]} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /How to make the video/ }));
    expect(screen.getByRole("button", { name: "Read at start" })).toBeDisabled();
    expect(screen.getByText("Only a text file can be read at the start.")).toBeInTheDocument();
  });

  it("asks twice before removing one", async () => {
    const remove = vi.spyOn(api, "removeTaskAttachment").mockResolvedValue(undefined);
    render(<Harness start={[att()]} />);
    fireEvent.click(screen.getByRole("button", { name: /How to make the video/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remove it" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("t1", "a1"));
    expect(await screen.findByTestId("summary")).toHaveTextContent("None");
  });

  it("adds picked artifacts and dims the ones a run can't read", async () => {
    vi.spyOn(api, "taskAttachable").mockResolvedValue([
      {
        chat_id: "c1",
        title: "Morning brief",
        at: "2026-12-21T07:00:00Z",
        items: [
          { key: "doc:1", kind: "Document", title: "Shot list", allowed: true },
          { key: "img:2", kind: "Picture", title: "Lab results", allowed: false },
        ],
      },
    ]);
    const pick = vi
      .spyOn(api, "attachFromArtifacts")
      .mockResolvedValue({ added: [att({ id: "a9", name: "Shot list" })], refused: [] });
    render(<Harness start={[]} />);
    fireEvent.click(screen.getByRole("button", { name: /From Artifacts/ }));
    const shot = await screen.findByRole("button", { name: /Shot list/ });
    expect(screen.getByRole("button", { name: /Lab results/ })).toBeDisabled();
    fireEvent.click(shot);
    fireEvent.click(screen.getByRole("button", { name: "Add 1" }));
    await waitFor(() => expect(pick).toHaveBeenCalledWith("t1", [{ chat_id: "c1", key: "doc:1" }]));
    expect(await screen.findByTestId("summary")).toHaveTextContent("1");
  });
});
