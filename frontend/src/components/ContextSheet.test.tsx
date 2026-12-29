import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ContextStream, SessionContextView } from "../api/client";
import { ContextSheet, fmtCells, fmtSpan } from "./ContextSheet";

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
};

const USAGE = { used: 40_000, base: 30_000, window: 1_048_576 };

describe("ContextSheet", () => {
  it("names the chat's model and engine, and reads the chat's own prompt against its window", async () => {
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
    // A chat waiting on three helpers: sessions keep most of the pool while nothing runs.
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => VIEW} />);
    const whole = (await screen.findByText("Whole KV pool")).parentElement as HTMLElement;
    expect(whole).toHaveTextContent("90%");
    // The helper's call is on record as running before any slot has a fill.
    expect(whole).toHaveTextContent("1.4M of 1.5M held, a request starting");
    expect(screen.queryByText(/While this chat waits for you/)).toBeNull();
    expect(document.querySelector(".ctxs-legend")).toHaveTextContent("Kept between turns 1.4M");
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

  it("reads nothing running when Gufo's unreclaimable floor is all that is not idle", async () => {
    // The box at 21:16 UTC on 2026-12-29: a 1M pool, 998k held, 962k reclaimable, no request
    // in flight. It read "Working 36k" beside "1M of 1M held".
    const cells = 1_048_576;
    const per = 12_694;
    const view: SessionContextView = {
      ...VIEW,
      pool: {
        n_ctx: cells,
        now: 1000,
        slots: [
          { used: 0, busy: false },
          { used: 0, busy: false },
        ],
        engine_cache: {
          shared_bytes: cells * per,
          held_bytes: 1_021_952 * per,
          idle_bytes: 985_088 * per,
          ram_bytes: null,
          reused_tokens: null,
          prompt_tokens: null,
          disk_tier: true,
        },
        streams: (VIEW.pool?.streams ?? []).map((st) => ({ ...st, running: false })),
      },
    };
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => view} />);
    const whole = (await screen.findByText("Whole KV pool")).parentElement as HTMLElement;
    expect(whole).toHaveTextContent("97%");
    expect(whole).toHaveTextContent("998k of 1M held, nothing running now");
    const legend = document.querySelector(".ctxs-legend") as HTMLElement;
    expect(legend).toHaveTextContent("Running 0");
    expect(legend).toHaveTextContent("Kept between turns 998k");
    expect(legend).toHaveTextContent("Free 26k");
    expect(screen.getByText(/its prompt can still be in the kept part/)).toBeInTheDocument();
  });

  it("counts a fill from a server too old to send busy, and never rounds a part up to the pool", async () => {
    const cells = 1_048_576;
    const view: SessionContextView = {
      ...VIEW,
      pool: {
        n_ctx: cells,
        now: 1000,
        slots: [{ used: 1_022_000 }],
        // The gauge lags a request still reading its prompt.
        engine_cache: {
          shared_bytes: cells * 10,
          held_bytes: 500 * 1024 * 10,
          idle_bytes: 0,
          ram_bytes: null,
          reused_tokens: null,
          prompt_tokens: null,
          disk_tier: false,
        },
        streams: [],
      },
    };
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => view} />);
    const whole = (await screen.findByText("Whole KV pool")).parentElement as HTMLElement;
    expect(whole).toHaveTextContent("998k of 1M held, 998k running now");
    const legend = document.querySelector(".ctxs-legend") as HTMLElement;
    expect(legend).toHaveTextContent("Running 998k");
    expect(legend).toHaveTextContent("Kept between turns 0");
    expect(screen.queryByText(/While this chat waits for you/)).toBeNull();
  });

  it("reads the running part from the busy slots, and the rest of what is held as kept", async () => {
    const cells = 1_048_576;
    const view: SessionContextView = {
      ...VIEW,
      pool: {
        n_ctx: cells,
        now: 1000,
        // A finished slot an older engine still reports a fill for is not running.
        slots: [
          { used: 400_000, busy: true },
          { used: 50_000, busy: false },
        ],
        engine_cache: {
          shared_bytes: cells * 10,
          held_bytes: 900 * 1024 * 10,
          idle_bytes: 0,
          ram_bytes: null,
          reused_tokens: null,
          prompt_tokens: null,
          disk_tier: false,
        },
        streams: [{ ...(VIEW.pool?.streams?.[0] as ContextStream), running: true }],
      },
    };
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => view} />);
    const whole = (await screen.findByText("Whole KV pool")).parentElement as HTMLElement;
    expect(whole).toHaveTextContent("900k of 1M held, 391k running now");
    const legend = document.querySelector(".ctxs-legend") as HTMLElement;
    expect(legend).toHaveTextContent("Running 391k");
    expect(legend).toHaveTextContent("Kept between turns 509k");
    expect(screen.queryByText(/While this chat waits for you/)).toBeNull();
  });

  it("reads a pool with no gauges and no streams, and tolerates a server that sends slot rows", async () => {
    const bare: SessionContextView = {
      ...VIEW,
      pool: { n_ctx: POOL_CELLS, slots: [{ used: 0 }, { used: null }] },
    };
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => bare} />);
    expect(await screen.findByText(/Nothing has run on this engine/)).toBeInTheDocument();
    expect(document.querySelector(".ctxs-legend")).toHaveTextContent("Running");
    expect(screen.getByText(/keeps its own prompt cache/)).toBeInTheDocument();
  });

  it("names Gufo's disk tier when its model saves persona prefixes to the SSD", async () => {
    const pool = VIEW.pool as NonNullable<SessionContextView["pool"]>;
    const cache = pool.engine_cache as NonNullable<typeof pool.engine_cache>;
    const view = {
      ...VIEW,
      pool: { ...pool, engine_cache: { ...cache, disk_tier: true } },
    };
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={async () => view} />);
    expect(await screen.findByText(/persona prefixes saved to the SSD/)).toBeInTheDocument();
    expect(screen.queryByText(/not saved to the SSD/)).toBeNull();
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
        load={async () => ({ model: null, pool: null })}
      />,
    );
    const list = await screen.findByRole("list", {
      name: "Slots this chat used",
    });
    expect(within(list).getByText("Plan steps")).toBeInTheDocument();
  });

  it("has no Disk cache tab: the retired engines' files are gone", async () => {
    const load = vi.fn(async () => VIEW);
    render(<ContextSheet sessionId="s" usage={USAGE} onClose={vi.fn()} load={load} />);
    await screen.findByText(/reasoning High/);
    expect(load).toHaveBeenLastCalledWith("s");
    expect(screen.queryByRole("tab")).toBeNull();
    expect(screen.queryByText(/Disk cache/)).toBeNull();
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

  it("shows the levels but leaves setting them to Server settings", async () => {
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
      />,
    );
    const card = await screen.findByRole("region", { name: "Compaction" });
    expect(card).toHaveTextContent("auto 512k");
    // The two levels are for every chat, so they moved to Server settings → Engine & models.
    expect(screen.queryByLabelText("Suggest compacting at")).toBeNull();
    expect(screen.queryByLabelText("Compact by itself at")).toBeNull();
    expect(card).toHaveTextContent("Server settings → Engine & models");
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
});
