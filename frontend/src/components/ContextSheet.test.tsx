import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { SessionContextView } from "../api/client";
import { ContextSheet, fmtCells, fmtSpan, fmtWhen } from "./ContextSheet";

const POOL_CELLS = 1_572_864;

// Gufo's pool as the server reads it: the streams that ran on it in the last hour and its own
// gauges (no slot is a chat's, since its sessions float).
const VIEW: SessionContextView = {
  model: { label: "Qwen4 35B-A3B", engine: "Gufo", reasoning_effort: "high" },
  pool: {
    n_ctx: POOL_CELLS,
    now: 1000,
    engine_cache: {
      shared_bytes: POOL_CELLS * 10,
      held_bytes: POOL_CELLS * 9,
      idle_bytes: POOL_CELLS * 8,
      ram_bytes: 16 * 1024 ** 3,
      reused_tokens: 965,
      prompt_tokens: 1000,
      disk_tier: false,
    },
    streams: [
      {
        whose: "this chat",
        title: "Sky",
        kind: "Chat",
        prompt: 61_609,
        cached: 57_421,
        calls: 6,
        running: false,
        last_used: 990,
      },
      {
        whose: "helper",
        title: "ISS passes",
        kind: "Sub-agent",
        prompt: 28_716,
        cached: 27_435,
        calls: 10,
        running: true,
        last_used: 1000,
      },
      {
        whose: "other",
        title: "Toy Squirrel",
        kind: "Chat",
        prompt: 160_822,
        cached: 160_688,
        calls: 39,
        running: false,
        last_used: 1000 - 11 * 60,
      },
    ],
  },
  // What the retired llama.cpp engines left on the SSD.
  disk: {
    total_bytes: 3.5 * 1024 ** 3,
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
  it("names the chat's model and engine, and reads the chat's own prompt against its window", async () => {
    render(
      <ContextSheet
        sessionId="s"
        usage={{ used: 112_000, base: 112_000, window: 1_048_576, slot: "interactive" }}
        onClose={vi.fn()}
        load={async () => VIEW}
      />,
    );
    await screen.findByText("Qwen4 35B-A3B · Gufo engine · reasoning High");
    const tile = screen.getByText("This chat").parentElement as HTMLElement;
    expect(tile).toHaveTextContent("11%");
    expect(tile).toHaveTextContent("109k of its 1M window");
    // The retired engines' pinned-slot views are gone.
    expect(screen.queryByText("Warm and ready")).toBeNull();
    expect(screen.queryByText("Release order")).toBeNull();
    expect(screen.queryByText("Release idle conversations after")).toBeNull();
  });

  it("lists every stream on Gufo and reads its pool from Gufo's own gauges", async () => {
    // A chat waiting on three helpers: idle sessions held most of the pool while nothing ran.
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => VIEW} />);
    const whole = (await screen.findByText("Whole KV pool")).parentElement as HTMLElement;
    expect(whole).toHaveTextContent("90%");
    expect(whole).toHaveTextContent("1.4M of 1.5M held, 1.2M by idle sessions");
    expect(document.querySelector(".ctxs-legend")).toHaveTextContent("Kept idle 1.2M");
    const list = screen.getByRole("list", { name: "Streams on this engine" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((r) => r.querySelector(".ctxs-title")?.textContent)).toEqual([
      "Sky",
      "ISS passes",
      "Toy Squirrel",
    ]);
    expect(rows[0]).toHaveTextContent("this chat");
    expect(rows[0]).toHaveTextContent("93% of its last prompt from cache");
    expect(rows[1]).toHaveTextContent("helper");
    expect(rows[1]).toHaveTextContent("working now");
    expect(rows[2]).toHaveTextContent("11 min ago");
    expect(screen.getByText(/16.0 GB kept in RAM · 97% of prompt tokens/)).toHaveTextContent(
      "not saved to the SSD on this engine yet",
    );
  });

  it("reads a pool with no gauges and no streams, and tolerates a server that sends slot rows", async () => {
    const bare: SessionContextView = {
      ...VIEW,
      pool: { n_ctx: POOL_CELLS, slots: [{ used: 0 }, { used: null }] },
    };
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => bare} />);
    expect(await screen.findByText(/Nothing has run on this engine/)).toBeInTheDocument();
    expect(document.querySelector(".ctxs-legend")).toHaveTextContent("Working");
    expect(screen.getByText(/keeps its own prompt cache/)).toBeInTheDocument();
  });

  it("names Gufo's disk tier when its model saves persona prefixes to the SSD", async () => {
    const pool = VIEW.pool as NonNullable<SessionContextView["pool"]>;
    const cache = pool.engine_cache as NonNullable<typeof pool.engine_cache>;
    const view = { ...VIEW, pool: { ...pool, engine_cache: { ...cache, disk_tier: true } } };
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => view} />);
    expect(await screen.findByText(/persona prefixes saved to the SSD/)).toBeInTheDocument();
    expect(screen.queryByText(/not saved to the SSD/)).toBeNull();
  });

  it("lists the retired engines' leftover files on the Disk cache tab", async () => {
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => VIEW} />);
    await screen.findByText(/reasoning High/);
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    expect(await screen.findByText("3.5 GB")).toBeInTheDocument();
    expect(screen.getByText(/on the SSD · 4 files/)).toBeInTheDocument();
    expect(screen.getByText(/Gufo keeps its own cache, so none of these/)).toBeInTheDocument();
    // No per-engine budget and no switching back: there is no other engine.
    expect(screen.queryByText(/budget/)).toBeNull();
    expect(screen.queryByText(/switch back/)).toBeNull();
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

  it("leaves out the conversations heading when none were saved", async () => {
    const disk = VIEW.disk as NonNullable<SessionContextView["disk"]>;
    const none = { ...VIEW, disk: { ...disk, conversations: [] } };
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => none} />);
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    await screen.findByRole("list", { name: "Prompt prefixes" });
    expect(screen.queryByText(/Saved conversations/)).toBeNull();
    expect(screen.queryByText(/Keep chats on disk/)).toBeNull();
  });

  it("falls back to the chat's own recorded fill when there is no pool to read", async () => {
    const usage = {
      ...USAGE,
      slots: { scheduled: { used: 412_000, window: 1_048_576 } },
    };
    render(
      <ContextSheet
        sessionId="s"
        usage={usage}
        onClose={vi.fn()}
        load={async () => ({ model: null, pool: null, disk: null })}
      />,
    );
    const list = await screen.findByRole("list", {
      name: "Slots this chat used",
    });
    expect(within(list).getByText("Plan steps")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    expect(await screen.findByText("No prompt-cache files on the SSD.")).toBeInTheDocument();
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
  const LEVELS = {
    window: 1_048_576,
    suggest: 393_216,
    force: 524_288,
    keep: 196_608,
  };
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
    const small = {
      window: 262_144,
      suggest: 157_286,
      force: 209_715,
      keep: 131_072,
    };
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

  it("follows the prompt live while a turn runs, before the server has a figure", async () => {
    // A first turn: the server has 0, the stream's own count already 391k.
    render(
      <ContextSheet
        sessionId="c8"
        usage={{
          ...USAGE,
          slots: { interactive: { used: 400_000, window: 1_048_576 } },
        }}
        onClose={vi.fn()}
        load={async () => at(0)}
        onCompactRequest={vi.fn()}
      />,
    );
    const live = await screen.findByRole("region", { name: "Compaction" });
    expect(live).toHaveTextContent("391k / 1M");
    expect(live).toHaveTextContent("Time to compact");
  });

  it("reads the meter's figure for the chat's slot, so a plan step's growth shows in both", async () => {
    // Plan steps grew the chat from 226k to 230k (`chatHeadline`); its slot record is still 226k.
    render(
      <ContextSheet
        sessionId="c8"
        usage={{
          used: 235_520,
          base: 231_424,
          window: 1_048_576,
          slot: "interactive",
          slots: { interactive: { used: 231_424, window: 1_048_576 } },
        }}
        onClose={vi.fn()}
        load={async () => at(231_424)}
        onCompactRequest={vi.fn()}
      />,
    );
    const card = await screen.findByRole("region", { name: "Compaction" });
    expect(card).toHaveTextContent("230k / 1M");
  });

  it("lets the owner move both levels, and picking the default stores 0", async () => {
    const setLevel = vi.fn(async () => ({}));
    const own = {
      ...LEVELS,
      suggest_default: LEVELS.suggest,
      force_default: LEVELS.force,
      max_level: 996_147,
    };
    render(
      <ContextSheet
        sessionId="c9"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => ({
          ...at(0),
          compaction: { ...own, prompt: 100_000 },
        })}
        onCompactRequest={vi.fn()}
        setCompactLevel={setLevel}
      />,
    );
    const auto = (await screen.findByLabelText("Compact by itself at")) as HTMLSelectElement;
    expect(auto.value).toBe(String(LEVELS.force));
    expect(within(auto).getByRole("option", { name: "512k (default)" })).toBeTruthy();
    // Suggest offers nothing past the auto level.
    const suggest = screen.getByLabelText("Suggest compacting at") as HTMLSelectElement;
    const offered = [...suggest.options].map((o) => Number(o.value));
    expect(Math.max(...offered)).toBe(LEVELS.force);
    // Nor anything under the trim level, which would leave a compaction nothing to trim.
    expect(Math.min(...offered)).toBe(LEVELS.keep);
    fireEvent.change(auto, { target: { value: String(768 * 1024) } });
    expect(setLevel).toHaveBeenCalledWith("force", 768 * 1024);
    // The pick shows at once, before the next read agrees.
    expect(auto.value).toBe(String(768 * 1024));
    expect(screen.getByRole("region", { name: "Compaction" })).toHaveTextContent("auto 768k");
    fireEvent.change(auto, { target: { value: String(LEVELS.force) } });
    expect(setLevel).toHaveBeenLastCalledWith("force", 0);
  });

  it("puts a level back and says so when the box refuses it", async () => {
    const setLevel = vi.fn(() => Promise.reject(new Error("422")));
    const own = {
      ...LEVELS,
      suggest_default: LEVELS.suggest,
      force_default: LEVELS.force,
      max_level: 996_147,
    };
    render(
      <ContextSheet
        sessionId="c10"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => ({
          ...at(0),
          compaction: { ...own, prompt: 100_000 },
        })}
        onCompactRequest={vi.fn()}
        setCompactLevel={setLevel}
      />,
    );
    const auto = (await screen.findByLabelText("Compact by itself at")) as HTMLSelectElement;
    fireEvent.change(auto, { target: { value: String(768 * 1024) } });
    await waitFor(() => expect(screen.getByText(/didn't take that/)).toBeInTheDocument());
    expect(auto.value).toBe(String(LEVELS.force));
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

  it("reads spans in hours and minutes", () => {
    expect(fmtSpan(0)).toBe("<1 min");
    expect(fmtSpan(47.9)).toBe("47 min");
    expect(fmtSpan(180)).toBe("3 h");
    expect(fmtSpan(190)).toBe("3 h 10 min");
    expect(fmtSpan(-5)).toBe("<1 min");
  });

  it("names a time by its day", () => {
    const now = new Date(2026, 11, 5, 16, 40);
    const at = (d: Date) => d.getTime() / 1000;
    expect(fmtWhen(at(new Date(2026, 11, 5, 16, 31)), now)).toMatch(/^Today /);
    expect(fmtWhen(at(new Date(2026, 11, 4, 19, 48)), now)).toMatch(/^Yesterday /);
    expect(fmtWhen(at(new Date(2026, 11, 2, 20, 20)), now)).not.toMatch(/Today|Yesterday/);
  });
});
