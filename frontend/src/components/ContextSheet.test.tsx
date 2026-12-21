import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ContextSlot, SessionContextView } from "../api/client";
import { ContextSheet, fmtCells, fmtSpan, fmtWhen } from "./ContextSheet";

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

// The server's clock at the read: ages count from it, not from the phone's.
const NOW = 1_765_000_000;
const ago = (min: number) => NOW - min * 60;

const VIEW: SessionContextView = {
  model: { label: "Qwen4 35B-A3B", engine: "Pooled", reasoning_effort: "high" },
  pool: {
    n_ctx: 2_097_152,
    idle_timeout_s: 12 * 3600,
    now: NOW,
    slots: [
      // This chat, decoding now.
      slot({
        slot: 0,
        state: "conversation",
        title: "Slot plans",
        used: 188_416,
        mine: true,
        busy: true,
        last_used: ago(0),
        holds: "recent_conversation",
      }),
      slot({
        slot: 1,
        state: "warm",
        role: "ingest",
        label: "Ingest and analysis",
        cap: 131_072,
        used: 22_528,
        holds: "warm_prefix",
      }),
      // Idle conversations, out of order: the queue sorts them oldest first.
      slot({
        slot: 2,
        state: "conversation",
        title: "Garden layout",
        used: 215_040,
        last_used: ago(190),
        disk: { kind: "saved", at: null, tokens: 155_648 },
      }),
      slot({
        slot: 3,
        state: "conversation",
        role: "research",
        label: "Research and sub-agents",
        cap: 524_288,
        used: 489_472,
        mine: true,
        last_used: ago(9),
      }),
      slot({
        slot: 4,
        state: "conversation",
        title: "Taxes 2026",
        used: 98_304,
        last_used: ago(560),
      }),
      slot({
        slot: 5,
        state: "warm",
        label: "jerv chat",
        used: 29_696,
        holds: "warm_prefix",
      }),
      slot({ slot: 6, state: "free", role: "free", label: "Free", used: 0 }),
      slot({ slot: 7, state: "free", role: "free", label: "Free", used: 0 }),
    ],
  },
  disk: {
    total_bytes: 3.5 * 1024 ** 3,
    budget_bytes: 40 * 1024 ** 3,
    engines: [
      {
        engine: "Pooled",
        bytes: 3 * 1024 ** 3,
        budget_bytes: 40 * 1024 ** 3,
        current: true,
      },
      {
        engine: "Standard",
        bytes: 0.5 * 1024 ** 3,
        budget_bytes: 40 * 1024 ** 3,
        current: false,
      },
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
  it("shows this chat's share, the whole pool's, and the pool in four parts", async () => {
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => VIEW}
      />,
    );
    await screen.findByText("Qwen4 35B-A3B · Pooled engine · reasoning High");
    // This chat: 184k + 478k of the 2M pool = 32%; everything: 1016k = 50%.
    expect(screen.getByText("This chat").parentElement).toHaveTextContent(
      "32%",
    );
    expect(screen.getByText("This chat").parentElement).toHaveTextContent(
      "in 2 slots",
    );
    expect(screen.getByText("Whole KV pool").parentElement).toHaveTextContent(
      "50%",
    );
    const legend = document.querySelector(".ctxs-legend") as HTMLElement;
    expect(legend).toHaveTextContent("This chat 662k");
    expect(legend).toHaveTextContent("Other conversations 306k");
    expect(legend).toHaveTextContent("Warm 51k");
    expect(legend).toHaveTextContent("Free 1M");
    expect(document.querySelectorAll(".ctxs-poolbar span")).toHaveLength(3);
  });

  it("lists warm prefixes as chips, with the free slots counted", async () => {
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => VIEW}
      />,
    );
    const warm = await screen.findByLabelText("Warm and ready");
    expect(within(warm).getByText("Ingest and analysis")).toBeInTheDocument();
    expect(within(warm).getByText("jerv chat")).toBeInTheDocument();
    expect(screen.getByText("2 roles · 2 slots free")).toBeInTheDocument();
  });

  it("queues idle conversations oldest first, with time left, and working ones below", async () => {
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => VIEW}
      />,
    );
    const list = await screen.findByRole("list", { name: "Release order" });
    const items = within(list).getAllByRole("listitem");
    expect(
      items.map(
        (r) => r.querySelector(".ctxs-name")?.textContent ?? r.textContent,
      ),
    ).toEqual([
      "Taxes 2026",
      "Garden layout",
      "Research and sub-agents",
      "Working now · never released",
      "Slot plans",
    ]);
    const [taxes, garden, research, , mine] = items as HTMLElement[];
    expect(taxes).toHaveTextContent("released next");
    expect(taxes).toHaveTextContent("idle 9 h 20 min · 2 h 40 min left");
    expect(garden).not.toHaveTextContent("released next");
    expect(garden).toHaveTextContent("idle 3 h 10 min · 8 h 50 min left");
    expect(research).toHaveTextContent("this chat");
    expect(research).toHaveTextContent("idle 9 min · 11 h 51 min left");
    // The amber bar is the time left before the timeout.
    const clock = garden?.querySelector(
      ".ctxs-clock .ctxs-fill",
    ) as HTMLElement;
    expect(clock.style.width).toMatch(/^73\.6/);
    // Working now: never released, so no clock and no time left.
    expect(mine).toHaveTextContent("this chat");
    expect(mine).toHaveTextContent("working now");
    expect(mine).not.toHaveTextContent("left");
    expect(mine?.querySelector(".ctxs-clock")).toBeNull();
    // The chip says "working now"; the dot inside the row's button is decoration.
    expect(mine?.querySelector(".ctxs-busy")).toHaveAttribute(
      "aria-hidden",
      "true",
    );
  });

  it("puts a conversation unused since the box restarted first, with no clock", async () => {
    const pool = VIEW.pool as NonNullable<SessionContextView["pool"]>;
    const unknown = slot({
      slot: 8,
      state: "conversation",
      title: "Old chat",
      used: 4096,
    });
    const view = {
      ...VIEW,
      pool: { ...pool, slots: [...pool.slots, unknown] },
    };
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => view}
      />,
    );
    const list = await screen.findByRole("list", { name: "Release order" });
    const [first, second] = within(list).getAllByRole(
      "listitem",
    ) as HTMLElement[];
    // The box counts a slot with no last use as the oldest: it goes first.
    expect(first).toHaveTextContent("Old chat");
    expect(first).toHaveTextContent("released next");
    expect(first).toHaveTextContent("idle —");
    expect(first).not.toHaveTextContent("left");
    expect(first?.querySelector(".ctxs-clock")).toBeNull();
    expect(second).toHaveTextContent("Taxes 2026");
    fireEvent.click(within(first as HTMLElement).getByRole("button"));
    expect(first).toHaveTextContent("last used not since the box restarted");
    expect(first).toHaveTextContent(
      "Released oldest first if a turn needs room.",
    );
  });

  it("opens a row to say when it goes and whether it was saved", async () => {
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => VIEW}
      />,
    );
    const list = await screen.findByRole("list", { name: "Release order" });
    const garden = within(list).getByRole("button", { name: /Garden layout/ });
    expect(garden).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(garden);
    expect(garden).toHaveAttribute("aria-expanded", "true");
    const detail = document.getElementById(
      garden.getAttribute("aria-controls") ?? "",
    );
    expect(detail).toHaveClass("ctxs-detail");
    const row = garden.closest("li") as HTMLElement;
    expect(row).toHaveTextContent("jerv chat A · last used 3 h 10 min ago");
    expect(row).toHaveTextContent(
      "Released in 8 h 50 min if idle, or sooner if a turn needs room.",
    );
    expect(row).toHaveTextContent("⤒ Saved to disk · 152k");
    const mine = within(list).getByRole("button", { name: /Slot plans/ });
    fireEvent.click(mine);
    expect(mine.closest("li")).toHaveTextContent(
      "Never released while working.",
    );
  });

  it("sets the idle timeout from the sheet and counts time left against the pick", async () => {
    const setIdleTimeout = vi.fn(async () => ({}));
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => VIEW}
        setIdleTimeout={setIdleTimeout}
      />,
    );
    const select = (await screen.findByLabelText(
      "Release idle conversations after",
    )) as HTMLSelectElement;
    // Its <label> names it; a second name would only shadow that.
    expect(select).not.toHaveAttribute("aria-label");
    expect(select.value).toBe("720");
    expect([...select.options].map((o) => o.textContent)).toEqual([
      "6 hours",
      "12 hours",
      "24 hours",
    ]);
    fireEvent.change(select, { target: { value: "360" } });
    expect(setIdleTimeout).toHaveBeenCalledWith(360);
    expect(select.value).toBe("360");
    const list = screen.getByRole("list", { name: "Release order" });
    expect(within(list).getAllByRole("listitem")[0]).toHaveTextContent(
      "idle 9 h 20 min · due now",
    );
  });

  it("shows what the box stored once the pick is saved, even when it differs", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      // The box took the PUT but holds 7 h 30 min (clamped, or set again elsewhere): the
      // next read after the save wins over the pick.
      const pool = VIEW.pool as NonNullable<SessionContextView["pool"]>;
      let stored = 720;
      const load = vi.fn(async () => ({
        ...VIEW,
        pool: { ...pool, idle_timeout_s: stored * 60 },
      }));
      const setIdleTimeout = vi.fn(async () => {
        stored = 450;
        return {};
      });
      render(
        <ContextSheet
          sessionId="s"
          usage={USAGE}
          onClose={vi.fn()}
          load={load}
          setIdleTimeout={setIdleTimeout}
        />,
      );
      const select = (await screen.findByLabelText(
        "Release idle conversations after",
      )) as HTMLSelectElement;
      fireEvent.change(select, { target: { value: "360" } });
      expect(select.value).toBe("360");
      await vi.advanceTimersByTimeAsync(3000);
      await waitFor(() => expect(select.value).toBe("450"));
    } finally {
      vi.useRealTimers();
    }
  });

  it("puts the pick back and says so when the box refuses it", async () => {
    const setIdleTimeout = vi.fn(() => Promise.reject(new Error("422")));
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => VIEW}
        setIdleTimeout={setIdleTimeout}
      />,
    );
    const select = (await screen.findByLabelText(
      "Release idle conversations after",
    )) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "1440" } });
    expect(await screen.findByText(/didn't take that/)).toBeInTheDocument();
    expect(select.value).toBe("720");
  });

  it("shows a timeout set elsewhere as it is, and no control without one", async () => {
    const pool = VIEW.pool as NonNullable<SessionContextView["pool"]>;
    const odd = { ...VIEW, pool: { ...pool, idle_timeout_s: 450 * 60 } };
    const { unmount } = render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => odd}
      />,
    );
    const select = (await screen.findByLabelText(
      "Release idle conversations after",
    )) as HTMLSelectElement;
    expect(select.value).toBe("450");
    expect(select.selectedOptions[0]).toHaveTextContent("7 h 30 min");
    unmount();
    const none = { ...VIEW, pool: { ...pool, idle_timeout_s: null } };
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => none}
      />,
    );
    await screen.findByRole("list", { name: "Release order" });
    expect(
      screen.queryByLabelText("Release idle conversations after"),
    ).toBeNull();
  });

  it("lists every saved prompt cache on the Disk cache tab", async () => {
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => VIEW}
      />,
    );
    await screen.findByText(/reasoning High/);
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    // The budget holds per engine: the headline is this chat's engine's share, not the sum.
    expect(await screen.findByText("3.0 GB")).toBeInTheDocument();
    expect(
      screen.getByText(/of the 40 GB Pooled engine budget · 3 checkpoints/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /\+ 0.5 GB on the Standard engine, under its own 40 GB budget/,
      ),
    ).toBeInTheDocument();
    const convs = within(
      screen.getByRole("list", { name: "Saved conversations" }),
    ).getAllByRole("listitem");
    expect(convs[0]).toHaveTextContent("Saturday Afternoon Hello");
    expect(convs[0]).toHaveTextContent("jerv · 14 turns · 152k tokens");
    expect(convs[0]).toHaveTextContent("this chat");
    expect(convs[1]).toHaveTextContent("Other conversation");
    const prefixes = within(
      screen.getByRole("list", { name: "Prompt prefixes" }),
    ).getAllByRole("listitem");
    expect(prefixes[0]).toHaveTextContent("Scheduled tasks prefix");
    expect(prefixes[0]).toHaveTextContent(
      "Qwen4 35B-A3B · 31k tokens · last used",
    );
    expect(prefixes[1]).toHaveTextContent("retired model");
  });

  it("opens a prefix to show what it holds", async () => {
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => VIEW}
      />,
    );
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
    expect(old).toHaveTextContent(
      /Saved before the box described its prefixes/,
    );
  });

  it("says why there are no saved conversations", async () => {
    const disk = VIEW.disk as NonNullable<SessionContextView["disk"]>;
    const off = {
      ...VIEW,
      disk: { ...disk, conversations: [], conversations_enabled: false },
    };
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => off}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    expect(
      await screen.findByText(/Keep chats on disk is off/),
    ).toBeInTheDocument();
  });

  it("reads the chat's own prompt on an engine that places no slot for it", async () => {
    // Gufo: its slot map is empty, so the slot view read "0 of the pool, in 0 slots".
    const pool = VIEW.pool as NonNullable<SessionContextView["pool"]>;
    const floating: SessionContextView = {
      ...VIEW,
      pool: {
        ...pool,
        pins_slots: false,
        slots: pool.slots.map((s) => ({ ...s, mine: false, holds: null })),
      },
    };
    render(
      <ContextSheet
        sessionId="s"
        usage={{
          used: 112_000,
          base: 112_000,
          window: 1_048_576,
          slot: "interactive",
        }}
        onClose={vi.fn()}
        load={async () => floating}
      />,
    );
    const tile = (await screen.findByText("This chat"))
      .parentElement as HTMLElement;
    expect(tile).toHaveTextContent("11%");
    expect(tile).toHaveTextContent("109k of its 1M window");
    expect(screen.queryByText("Warm and ready")).toBeNull();
    expect(screen.queryByText("Release order")).toBeNull();
    expect(screen.queryByText("Release idle conversations after")).toBeNull();
    expect(document.querySelector(".ctxs-legend")).toHaveTextContent("Working");
    expect(
      screen.getByText(/Nothing has run on this engine/),
    ).toBeInTheDocument();
  });

  it("lists every stream on Gufo and reads its pool from Gufo's own gauges", async () => {
    // A chat waiting on three helpers: /slots reads 0 for every idle session, so the pool
    // read near empty while idle sessions held most of it and the helpers were nowhere.
    const pool = VIEW.pool as NonNullable<SessionContextView["pool"]>;
    const n = 1_572_864;
    const floating: SessionContextView = {
      ...VIEW,
      pool: {
        ...pool,
        n_ctx: n,
        now: 1000,
        pins_slots: false,
        slots: pool.slots.map((s) => ({
          ...s,
          mine: false,
          holds: null,
          used: 0,
        })),
        engine_cache: {
          shared_bytes: n * 10,
          held_bytes: n * 9,
          idle_bytes: n * 8,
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
    };
    render(
      <ContextSheet
        sessionId="s"
        usage={{
          used: 57_344,
          base: 57_344,
          window: 1_048_576,
          slot: "interactive",
        }}
        onClose={vi.fn()}
        load={async () => floating}
      />,
    );
    const whole = (await screen.findByText("Whole KV pool"))
      .parentElement as HTMLElement;
    expect(whole).toHaveTextContent("90%");
    expect(whole).toHaveTextContent("1.4M of 1.5M held, 1.2M by idle sessions");
    expect(document.querySelector(".ctxs-legend")).toHaveTextContent(
      "Kept idle 1.2M",
    );
    const list = screen.getByRole("list", { name: "Streams on this engine" });
    const rows = within(list).getAllByRole("listitem");
    expect(
      rows.map((r) => r.querySelector(".ctxs-title")?.textContent),
    ).toEqual(["Sky", "ISS passes", "Toy Squirrel"]);
    expect(rows[0]).toHaveTextContent("this chat");
    expect(rows[0]).toHaveTextContent("93% of its last prompt from cache");
    expect(rows[1]).toHaveTextContent("helper");
    expect(rows[1]).toHaveTextContent("working now");
    expect(rows[2]).toHaveTextContent("11 min ago");
    expect(
      screen.getByText(/16.0 GB kept in RAM · 97% of prompt tokens/),
    ).toHaveTextContent("not saved to the SSD on this engine yet");
  });

  it("says nothing on the SSD serves a chat whose engine saves none", async () => {
    const disk = VIEW.disk as NonNullable<SessionContextView["disk"]>;
    const gufo: SessionContextView = {
      ...VIEW,
      disk: {
        ...disk,
        engine_disk_tier: false,
        engines: [
          {
            engine: "Pooled",
            bytes: 41 * 1024 ** 3,
            budget_bytes: 40 * 1024 ** 3,
            current: false,
          },
        ],
      },
    };
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => gufo}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    expect(
      await screen.findByText(/keeps its prompt prefixes in its own cache/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/41.0 GB left by the Pooled engine/),
    ).toBeInTheDocument();
    expect(document.querySelector(".ctxs-total")).toBeNull();
    expect(
      screen.getByRole("list", { name: "Prompt prefixes" }),
    ).toBeInTheDocument();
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
    expect(
      await screen.findByText("No prompt cache on this box's engine."),
    ).toBeInTheDocument();
  });

  it("walks the SSD only while the Disk cache tab shows", async () => {
    const load = vi.fn(async () => VIEW);
    render(
      <ContextSheet
        sessionId="s"
        usage={USAGE}
        onClose={vi.fn()}
        load={load}
      />,
    );
    await screen.findByText(/reasoning High/);
    expect(load).toHaveBeenLastCalledWith("s", { disk: false });
    fireEvent.click(screen.getByRole("tab", { name: "Disk cache" }));
    await waitFor(() =>
      expect(load).toHaveBeenLastCalledWith("s", { disk: true }),
    );
    expect(screen.getByRole("tabpanel")).toHaveAttribute(
      "aria-labelledby",
      "ctxs-tab-disk",
    );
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
    await waitFor(() =>
      expect(screen.getByText(/didn't answer/)).toBeInTheDocument(),
    );
  });
});

describe("compaction card", () => {
  const LEVELS = {
    window: 1_048_576,
    suggest: 393_216,
    force: 524_288,
    keep: 196_608,
  };
  // No slot of this chat's in the pool, so the card reads the server's figure alone.
  const POOL = VIEW.pool
    ? { ...VIEW.pool, slots: VIEW.pool.slots.filter((s) => !s.mine) }
    : null;
  const at = (prompt: number): SessionContextView => ({
    ...VIEW,
    pool: POOL,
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
    expect(
      await screen.findByRole("button", { name: "Compact now" }),
    ).toBeTruthy();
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
      pool: POOL,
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
    expect(
      await screen.findByRole("button", { name: "Compact now" }),
    ).toBeTruthy();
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
    await waitFor(() =>
      expect(localStorage.getItem("jbrain.compactLater.c7")).toBeNull(),
    );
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
    // A first turn: the server has 0, the engine's slot for this chat already 188k.
    const { unmount } = render(
      <ContextSheet
        sessionId="c8"
        usage={USAGE}
        onClose={vi.fn()}
        load={async () => ({ ...VIEW, compaction: { ...LEVELS, prompt: 0 } })}
        onCompactRequest={vi.fn()}
      />,
    );
    const card = await screen.findByRole("region", { name: "Compaction" });
    expect(card).toHaveTextContent("184k / 1M");
    unmount();
    // The stream's own count wins once it has got further than the slot's last read.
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
    const auto = (await screen.findByLabelText(
      "Compact by itself at",
    )) as HTMLSelectElement;
    expect(auto.value).toBe(String(LEVELS.force));
    expect(
      within(auto).getByRole("option", { name: "512k (default)" }),
    ).toBeTruthy();
    // Suggest offers nothing past the auto level.
    const suggest = screen.getByLabelText(
      "Suggest compacting at",
    ) as HTMLSelectElement;
    const offered = [...suggest.options].map((o) => Number(o.value));
    expect(Math.max(...offered)).toBe(LEVELS.force);
    // Nor anything under the trim level, which would leave a compaction nothing to trim.
    expect(Math.min(...offered)).toBe(LEVELS.keep);
    fireEvent.change(auto, { target: { value: String(768 * 1024) } });
    expect(setLevel).toHaveBeenCalledWith("force", 768 * 1024);
    // The pick shows at once, before the next read agrees.
    expect(auto.value).toBe(String(768 * 1024));
    expect(
      screen.getByRole("region", { name: "Compaction" }),
    ).toHaveTextContent("auto 768k");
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
    const auto = (await screen.findByLabelText(
      "Compact by itself at",
    )) as HTMLSelectElement;
    fireEvent.change(auto, { target: { value: String(768 * 1024) } });
    await waitFor(() =>
      expect(screen.getByText(/didn't take that/)).toBeInTheDocument(),
    );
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

  it("reads spans in hours and minutes for a 12 h timeout", () => {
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
    expect(fmtWhen(at(new Date(2026, 11, 4, 19, 48)), now)).toMatch(
      /^Yesterday /,
    );
    expect(fmtWhen(at(new Date(2026, 11, 2, 20, 20)), now)).not.toMatch(
      /Today|Yesterday/,
    );
  });
});
