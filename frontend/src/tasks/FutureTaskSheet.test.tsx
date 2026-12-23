import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { FutureTaskSheet } from "./FutureTaskSheet";
import { HOUR, ftRow } from "./ftTestData";

afterEach(() => vi.restoreAllMocks());

function mount(row = ftRow()) {
  const onClose = vi.fn();
  const onChanged = vi.fn();
  const onOpenChat = vi.fn();
  render(
    <FutureTaskSheet row={row} onClose={onClose} onChanged={onChanged} onOpenChat={onOpenChat} />,
  );
  return { onClose, onChanged, onOpenChat };
}

describe("FutureTaskSheet", () => {
  it("nudges the time and saves only what changed", async () => {
    const row = ftRow();
    const edit = vi.spyOn(api, "editFutureTask").mockResolvedValue(row);
    const { onClose, onChanged } = mount(row);
    expect(screen.getByText("Runs at")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save" })).toHaveProperty("disabled", true);
    fireEvent.click(screen.getByRole("button", { name: "+1 day" }));
    fireEvent.click(screen.getByRole("button", { name: "+1 hour" }));
    const late = screen.getByRole("group", { name: "If it can’t start on time" });
    expect(late.classList.contains("pick-one")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Skip it" }));
    expect(screen.getByRole("button", { name: "Skip it" }).getAttribute("aria-pressed")).toBe(
      "true",
    );
    fireEvent.click(screen.getByRole("switch", { name: "Tell my phone when it’s done" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const [id, body] = edit.mock.calls[0] ?? [];
    expect(id).toBe("r1");
    expect(Date.parse(body?.fire_at ?? "")).toBe(Date.parse(row.fire_at) + 25 * HOUR);
    expect(body).toMatchObject({ late_hours: 0, notify_done: false });
    expect(body).not.toHaveProperty("title");
    expect(onChanged).toHaveBeenCalled();
  });

  it("shows the box's refusal in its own words and stays open", async () => {
    vi.spyOn(api, "editFutureTask").mockRejectedValue(
      new ApiError(409, "Every run has to fall within a year from now. Pick an earlier time."),
    );
    const { onClose } = mount();
    fireEvent.click(screen.getByRole("button", { name: "+1 week" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(
      await screen.findByText(
        "Every run has to fall within a year from now. Pick an earlier time.",
      ),
    ).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("edits the note as the owner's words", async () => {
    const edit = vi.spyOn(api, "editFutureTask").mockResolvedValue(ftRow());
    mount();
    fireEvent.change(screen.getByRole("textbox", { name: "What jerv will do" }), {
      target: { value: "Only the refund line." },
    });
    expect(screen.getByText(/Saved as your words/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(edit).toHaveBeenCalledWith("r1", { note: "Only the refund line." }));
  });

  it("on a repeat reads Next run and Cancel series, and shortens but never lengthens", async () => {
    const row = ftRow({
      series_id: "s1",
      every_minutes: 14 * 24 * 60,
      repeat_count: 6,
      repeat_index: 3,
      runs_left: 3,
      last_at: new Date(Date.now() + 40 * 24 * HOUR).toISOString(),
    });
    const edit = vi.spyOn(api, "editFutureTask").mockResolvedValue(row);
    const remove = vi.spyOn(api, "removeFutureTask").mockResolvedValue();
    mount(row);
    expect(screen.getByText("Next run")).toBeTruthy();
    expect(screen.getByText(/Every 2 weeks · 3 of 6 left · last run/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Repeat/ }));
    expect(screen.getByRole("button", { name: "One run more" })).toHaveProperty("disabled", true);
    fireEvent.click(screen.getByRole("button", { name: "One run fewer" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(edit).toHaveBeenCalledWith("r1", { repeat_count: 5 }));
    document.body.innerHTML = "";
    mount(row);
    fireEvent.click(screen.getByRole("button", { name: "Cancel series" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("r1"));
  });

  it("runs now through the lane and opens its chat from the head", async () => {
    const run = vi.spyOn(api, "runFutureTaskNow").mockResolvedValue(ftRow());
    const { onOpenChat, onClose } = mount();
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await waitFor(() => expect(run).toHaveBeenCalledWith("r1"));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    document.body.innerHTML = "";
    const again = mount();
    fireEvent.click(screen.getByRole("button", { name: "Refund for the blender ›" }));
    expect(again.onOpenChat).toHaveBeenCalledWith("c-blender", "jerv");
    expect(onOpenChat).not.toHaveBeenCalled();
  });

  it("gives a missed one-off a new time to go back on the books", async () => {
    const row = ftRow({ state: "missed", fire_at: new Date(Date.now() - 2 * HOUR).toISOString() });
    const edit = vi.spyOn(api, "editFutureTask").mockResolvedValue(row);
    mount(row);
    expect(screen.getByRole("button", { name: "Drop" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(edit).toHaveBeenCalled());
    expect(Date.parse(edit.mock.calls[0]?.[1].fire_at ?? "")).toBeGreaterThan(Date.now());
  });

  it("reads the row from the box when opened by id, as a chat's card does", async () => {
    vi.spyOn(api, "futureTaskRow").mockResolvedValue(ftRow({ title: "From the card" }));
    render(<FutureTaskSheet taskId="s9" onClose={vi.fn()} />);
    expect(await screen.findByDisplayValue("From the card")).toBeTruthy();
    // Inside its own chat there is no chat to open: the name is plain text.
    expect(screen.queryByRole("button", { name: /›$/ })).toBeNull();
  });
});
