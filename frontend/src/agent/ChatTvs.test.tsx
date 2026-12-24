import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ChatTvs } from "../api/client";
import { ChatTvsSection } from "./ChatTvs";

const NOW = 1_000_000;

function tvs(over: Partial<ChatTvs> = {}): ChatTvs {
  return {
    all: false,
    reachable: true,
    tvs: [
      { id: "p", name: "Parents TV", on: true, always: true, until: null },
      { id: "b", name: "Big TV", on: true, always: false, until: NOW + 3 * 86400 },
      { id: "t", name: "Twins TV", on: false, always: false, until: null },
    ],
    ...over,
  };
}

async function setup(state: ChatTvs = tvs()) {
  const load = vi.fn(async () => state);
  const switchAll = vi.fn(async () => undefined);
  const switchTv = vi.fn(async () => undefined);
  render(
    <ChatTvsSection
      chatId="chat-1"
      load={load}
      switchAll={switchAll}
      switchTv={switchTv}
      now={() => NOW}
    />,
  );
  fireEvent.click(await screen.findByRole("button", { name: /^Cast to TVs/ }));
  return { load, switchAll, switchTv };
}

describe("a chat's TVs", () => {
  it("says on its row which TVs skip the card", async () => {
    const cases: [ChatTvs, string][] = [
      [tvs(), "2 TVs"],
      [tvs({ all: true }), "All TVs"],
      [tvs({ tvs: tvs().tvs.slice(0, 1) }), "Parents TV"],
      [tvs({ tvs: tvs().tvs.slice(2) }), "Asks first"],
    ];
    for (const [state, value] of cases) {
      const { unmount } = render(<ChatTvsSection chatId="c" load={async () => state} />);
      expect(await screen.findByRole("button", { name: /^Cast to TVs/ })).toHaveTextContent(value);
      unmount();
    }
  });

  it("draws nothing with no TVs", async () => {
    const load = vi.fn(async () => tvs({ tvs: [] }));
    const { container } = render(<ChatTvsSection chatId="c" load={load} />);
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("switches one TV on, and off, in this chat", async () => {
    const { switchTv, load } = await setup();
    fireEvent.click(
      screen.getByRole("switch", { name: "Cast to Twins TV in this chat without asking" }),
    );
    await waitFor(() => expect(switchTv).toHaveBeenCalledWith("chat-1", "t", true));
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    fireEvent.click(
      screen.getByRole("switch", { name: "Cast to Big TV in this chat without asking" }),
    );
    await waitFor(() => expect(switchTv).toHaveBeenCalledWith("chat-1", "b", false));
    expect(screen.getByText("allowed from a card · 3 days left")).toBeInTheDocument();
    expect(screen.getByText("asks you first")).toBeInTheDocument();
  });

  it("switches all TVs, and holds the one-by-one switches while it is on", async () => {
    const { switchAll } = await setup(tvs({ all: true }));
    const parents = screen.getByRole("switch", {
      name: "Cast to Parents TV in this chat without asking",
    });
    expect(parents).toBeDisabled();
    expect(screen.getAllByText("on with All TVs")).toHaveLength(3);
    fireEvent.click(
      screen.getByRole("switch", { name: "Cast to all TVs in this chat without asking" }),
    );
    await waitFor(() => expect(switchAll).toHaveBeenCalledWith("chat-1", false));
  });

  it("says when the box can't see its TVs, and why a switch failed", async () => {
    const { ApiError } = await import("../api/client");
    const load = vi.fn(async () => tvs({ reachable: false }));
    const switchAll = vi.fn(async () => {
      throw new ApiError(503, "The TVs can’t be reached.");
    });
    render(<ChatTvsSection chatId="c" load={load} switchAll={switchAll} />);
    fireEvent.click(await screen.findByRole("button", { name: /^Cast to TVs/ }));
    expect(screen.getByText(/can’t see its TVs right now/)).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("switch", { name: "Cast to all TVs in this chat without asking" }),
    );
    expect(await screen.findByText("The TVs can’t be reached.")).toBeInTheDocument();
  });
});
