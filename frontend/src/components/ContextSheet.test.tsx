import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ContextSlot, SessionContextView } from "../api/client";
import { ContextSheet, fmtCells, fmtWhen } from "./ContextSheet";

function slot(over: Partial<ContextSlot>): ContextSlot {
  return {
    slot: 0,
    role: "interactive",
    label: "jerv chat A",
    cap: 1_048_576,
    used: 0,
    busy: false,
    holds: null,
    mine: false,
    disk: null,
    ...over,
  };
}

const VIEW: SessionContextView = {
  model: { label: "Qwen4 35B-A3B", engine: "Pooled", reasoning_effort: "high" },
  pool: {
    n_ctx: 2_097_152,
    slots: [
      slot({
        slot: 0,
        used: 188_416,
        mine: true,
        holds: "recent_conversation",
        disk: { kind: "restored", at: null, tokens: 155_648 },
      }),
      slot({ slot: 1, role: "ingest", label: "Ingest and analysis", cap: 131_072, used: 22_528 }),
      slot({
        slot: 3,
        role: "research",
        label: "Research",
        cap: 524_288,
        used: 489_472,
        mine: true,
        busy: true,
      }),
      slot({ slot: 4, role: "jcode", label: "jcode", used: 0 }),
    ],
  },
  disk: {
    total_bytes: 3.5 * 1024 ** 3,
    budget_bytes: 40 * 1024 ** 3,
    engines: [
      { engine: "Pooled", bytes: 3 * 1024 ** 3, budget_bytes: 40 * 1024 ** 3, current: true },
      { engine: "Standard", bytes: 0.5 * 1024 ** 3, budget_bytes: 40 * 1024 ** 3, current: false },
    ],
    conversations_enabled: true,
    conversations: [
      {
        title: "Saturday Afternoon Hello",
        agent: "jerv",
        turns: 14,
        tokens: 155_648,
        bytes: 2 * 1024 ** 3,
        saved_at: null,
        mine: true,
        engine: "Pooled",
      },
      {
        title: "Other conversation",
        agent: null,
        turns: null,
        tokens: 9_216,
        bytes: 0.5 * 1024 ** 3,
        saved_at: null,
        mine: false,
        engine: "Pooled",
      },
    ],
    prefixes: [
      {
        label: "Scheduled tasks prefix",
        role: "scheduled",
        tokens: 31_744,
        bytes: 0.5 * 1024 ** 3,
        last_used: 1_765_000_000,
        model: "Qwen4 35B-A3B",
        engine: "Pooled",
        retired: false,
        checkpoints: true,
        slot: 2,
        reasoning_effort: "high",
        tools: 12,
        system_chars: 18_000,
        system_head: "You run the owner's plans.",
      },
      {
        label: "Prompt prefix",
        role: null,
        tokens: 7_168,
        bytes: 0.5 * 1024 ** 3,
        last_used: 1_764_000_000,
        model: "gpt-oss-120b",
        engine: "Standard",
        retired: true,
        checkpoints: false,
        slot: null,
        reasoning_effort: null,
        tools: null,
        system_chars: null,
        system_head: null,
      },
    ],
  },
};

const USAGE = { used: 40_000, base: 30_000, window: 1_048_576 };

describe("ContextSheet", () => {
  it("shows this chat's share and the whole pool's, with this chat's slots first", async () => {
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => VIEW} />);
    await screen.findByText("Qwen4 35B-A3B · Pooled engine · reasoning High");
    // This chat: 184k + 478k of the 2M pool = 32%; everything: 700k = 33%.
    expect(screen.getByText("This chat").parentElement).toHaveTextContent("32%");
    expect(screen.getByText("This chat").parentElement).toHaveTextContent("in 2 slots");
    expect(screen.getByText("Whole KV pool").parentElement).toHaveTextContent("33%");
    const rows = within(screen.getByRole("list", { name: "All slots" })).getAllByRole("listitem");
    expect(rows.map((r) => r.querySelector(".ctxs-name")?.textContent)).toEqual([
      "jerv chat A",
      "Research",
      "Ingest and analysis",
      "jcode",
    ]);
    expect(rows[0]).toHaveTextContent("this chat");
    expect(rows[0]).toHaveTextContent("latest chat");
    expect(rows[0]).toHaveTextContent("⤓ Restored from disk · 152k");
    expect(rows[1]).toHaveClass("ctx-high");
    expect(within(rows[1] as HTMLElement).getByRole("img", { name: "working now" })).toBeTruthy();
    expect(rows[3]).toHaveTextContent("empty / 1M");
  });

  it("lists every saved prompt cache on the Disk cache tab", async () => {
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => VIEW} />);
    await screen.findByText(/reasoning High/);
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    // The budget holds per engine: the headline is this chat's engine's share, not the sum.
    expect(await screen.findByText("3.0 GB")).toBeInTheDocument();
    expect(
      screen.getByText(/of the 40 GB Pooled engine budget · 3 checkpoints/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/\+ 0.5 GB on the Standard engine, under its own 40 GB budget/),
    ).toBeInTheDocument();
    const convs = within(screen.getByRole("list", { name: "Saved conversations" })).getAllByRole(
      "listitem",
    );
    expect(convs[0]).toHaveTextContent("Saturday Afternoon Hello");
    expect(convs[0]).toHaveTextContent("jerv · 14 turns · 152k tokens");
    expect(convs[0]).toHaveTextContent("this chat");
    expect(convs[1]).toHaveTextContent("Other conversation");
    const prefixes = within(screen.getByRole("list", { name: "Prompt prefixes" })).getAllByRole(
      "listitem",
    );
    expect(prefixes[0]).toHaveTextContent("Scheduled tasks prefix");
    expect(prefixes[0]).toHaveTextContent("Qwen4 35B-A3B · 31k tokens · last used");
    expect(prefixes[1]).toHaveTextContent("retired model");
  });

  it("opens a prefix to show what it holds", async () => {
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => VIEW} />);
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    const list = await screen.findByRole("list", { name: "Prompt prefixes" });
    const [scheduled, retired] = within(list).getAllByRole("button");
    expect(scheduled).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(scheduled as HTMLElement);
    expect(scheduled).toHaveAttribute("aria-expanded", "true");
    const row = (scheduled as HTMLElement).closest("li") as HTMLElement;
    expect(row).toHaveTextContent("Slot2");
    expect(row).toHaveTextContent("ReasoningHigh");
    expect(row).toHaveTextContent("Tools12");
    expect(row).toHaveTextContent("System prompt · 18,000 characters");
    expect(row).toHaveTextContent("You run the owner's plans.…");
    fireEvent.click(retired as HTMLElement);
    const old = (retired as HTMLElement).closest("li") as HTMLElement;
    expect(old).toHaveTextContent("gpt-oss-120b (retired)");
    expect(old).toHaveTextContent(/Saved before the box described its prefixes/);
  });

  it("says why there are no saved conversations", async () => {
    const disk = VIEW.disk as NonNullable<SessionContextView["disk"]>;
    const off = { ...VIEW, disk: { ...disk, conversations: [], conversations_enabled: false } };
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => off} />);
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    expect(await screen.findByText(/Keep chats on disk is off/)).toBeInTheDocument();
  });

  it("falls back to the chat's own recorded fill when there is no pool to read", async () => {
    const usage = { ...USAGE, slots: { scheduled: { used: 412_000, window: 1_048_576 } } };
    render(
      <ContextSheet
        sessionId="s"
        usage={usage}
        onClose={vi.fn()}
        load={async () => ({ model: null, pool: null, disk: null })}
      />,
    );
    const list = await screen.findByRole("list", { name: "Slots this chat used" });
    expect(within(list).getByText("Plan steps")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    expect(await screen.findByText("No prompt cache on this box's engine.")).toBeInTheDocument();
  });

  it("walks the SSD only while the Disk cache tab shows", async () => {
    const load = vi.fn(async () => VIEW);
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={load} />);
    await screen.findByText(/reasoning High/);
    expect(load).toHaveBeenLastCalledWith("s", { disk: false });
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    await waitFor(() => expect(load).toHaveBeenLastCalledWith("s", { disk: true }));
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", "ctxs-tab-disk");
  });

  it("says so when the box does not answer", async () => {
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={() => Promise.reject(new Error("down"))}
      />,
    );
    await waitFor(() => expect(screen.getByText(/didn't answer/)).toBeInTheDocument());
  });
});

describe("compaction card", () => {
  const LEVELS = { window: 1_048_576, suggest: 393_216, force: 524_288, keep: 196_608 };
  const at = (prompt: number): SessionContextView => ({
    ...VIEW,
    compaction: { ...LEVELS, prompt },
  });

  it("marks both levels quietly while the chat is under the suggest level", async () => {
    render(
      <ContextSheet
        sessionId="c1"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => at(184_000)}
        onCompactRequest={vi.fn()}
      />,
    );
    const card = await screen.findByRole("region", { name: "Compaction" });
    expect(card).toHaveTextContent("This chat's prompt");
    expect(card).toHaveTextContent("suggest 384k");
    expect(card).toHaveTextContent("auto 512k");
    expect(card).not.toHaveClass("ctxs-compact-due");
    expect(within(card).queryByRole("button")).toBeNull();
  });

  it("offers Compact now past the suggest level and asks for it", async () => {
    const onRequest = vi.fn();
    render(
      <ContextSheet
        sessionId="c2"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => at(400_000)}
        onCompactRequest={onRequest}
      />,
    );
    const card = await screen.findByRole("region", { name: "Compaction" });
    expect(card).toHaveTextContent("Time to compact");
    expect(card).toHaveTextContent("trimmed to about 192k");
    fireEvent.click(within(card).getByRole("button", { name: "Compact now" }));
    expect(onRequest).toHaveBeenCalledWith(true);
  });

  it("hides the suggestion on Later until the chat grows another 64k", async () => {
    localStorage.removeItem("jbrain.compactLater.c3");
    const { unmount } = render(
      <ContextSheet
        sessionId="c3"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => at(400_000)}
        onCompactRequest={vi.fn()}
      />,
    );
    const card = await screen.findByRole("region", { name: "Compaction" });
    fireEvent.click(within(card).getByRole("button", { name: "Later" }));
    expect(card).not.toHaveClass("ctxs-compact-due");
    unmount();
    render(
      <ContextSheet
        sessionId="c3"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => at(400_000 + 65_536)}
        onCompactRequest={vi.fn()}
      />,
    );
    expect(await screen.findByRole("button", { name: "Compact now" })).toBeTruthy();
  });

  it("brings a Later back before the force level on a 262k window, and drops it after a compaction", async () => {
    const small = { window: 262_144, suggest: 157_286, force: 209_715, keep: 131_072 };
    localStorage.setItem("jbrain.compactLater.c7", "160000");
    const view = (prompt: number): SessionContextView => ({
      ...VIEW,
      compaction: { ...small, prompt },
    });
    const { unmount } = render(
      <ContextSheet
        sessionId="c7"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => view(190_000)}
        onCompactRequest={vi.fn()}
      />,
    );
    // Half the 52k between the levels past the Later: back before the chat compacts itself.
    expect(await screen.findByRole("button", { name: "Compact now" })).toBeTruthy();
    unmount();
    render(
      <ContextSheet
        sessionId="c7"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => view(140_000)}
        onCompactRequest={vi.fn()}
      />,
    );
    await screen.findByRole("region", { name: "Compaction" });
    await waitFor(() => expect(localStorage.getItem("jbrain.compactLater.c7")).toBeNull());
  });

  it("says the next message compacts once asked, and lets the owner cancel", async () => {
    const onRequest = vi.fn();
    render(
      <ContextSheet
        sessionId="c4"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => at(400_000)}
        compactRequested
        onCompactRequest={onRequest}
      />,
    );
    const card = await screen.findByRole("region", { name: "Compaction" });
    expect(card).toHaveTextContent("Compacts with your next message");
    fireEvent.click(within(card).getByRole("button", { name: "Cancel" }));
    expect(onRequest).toHaveBeenCalledWith(false);
  });

  it("past the force level says it will compact, with nothing to press", async () => {
    render(
      <ContextSheet
        sessionId="c5"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => at(530_000)}
        onCompactRequest={vi.fn()}
      />,
    );
    const card = await screen.findByRole("region", { name: "Compaction" });
    expect(card).toHaveTextContent("Compacts with your next message");
    expect(within(card).queryByRole("button")).toBeNull();
  });

  it("is absent on a route without levels, and for a chat on a picked model", async () => {
    const { unmount } = render(
      <ContextSheet
        sessionId="c6"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => VIEW}
        onCompactRequest={vi.fn()}
      />,
    );
    await screen.findByText(/reasoning High/);
    expect(screen.queryByRole("region", { name: "Compaction" })).toBeNull();
    unmount();
    render(
      <ContextSheet
        sessionId="c6"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => at(400_000)}
      />,
    );
    await screen.findByText(/reasoning High/);
    expect(screen.queryByRole("region", { name: "Compaction" })).toBeNull();
  });
});

describe("formatting", () => {
  it("reads cells in binary k and M", () => {
    expect(fmtCells(2_097_152)).toBe("2M");
    expect(fmtCells(524_288)).toBe("512k");
    expect(fmtCells(0)).toBe("0");
  });

  it("names a time by its day", () => {
    const now = new Date(2026, 11, 5, 16, 40);
    const at = (d: Date) => d.getTime() / 1000;
    expect(fmtWhen(at(new Date(2026, 11, 5, 16, 31)), now)).toMatch(/^Today /);
    expect(fmtWhen(at(new Date(2026, 11, 4, 19, 48)), now)).toMatch(/^Yesterday /);
    expect(fmtWhen(at(new Date(2026, 11, 2, 20, 20)), now)).not.toMatch(/Today|Yesterday/);
  });
});
