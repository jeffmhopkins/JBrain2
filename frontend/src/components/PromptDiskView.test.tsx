import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { PromptDisk, SessionContextView } from "../api/client";
import { ContextSheet } from "./ContextSheet";
import { PromptDiskLine, PromptDiskTab } from "./PromptDiskView";

const GB = 1024 ** 3;
const NOW = 1_800_000_000;

const DISK: PromptDisk = {
  model: "Qwen4 35B-A3B",
  status: "ok",
  budget_bytes: 32 * GB,
  held_bytes: 8 * GB,
  prompts: [
    {
      name: "jerv",
      tokens: 62_607,
      bytes: 2 * GB,
      saved_at: NOW - 3600,
      used_at: NOW - 180,
      current: true,
    },
    { name: "teacher", tokens: 5_645, bytes: GB, saved_at: null, used_at: null, current: true },
  ],
  older: [
    {
      name: "jerv",
      tokens: 62_233,
      bytes: 2 * GB,
      saved_at: NOW - 7200,
      used_at: null,
      current: false,
    },
  ],
  other_count: 2,
  other_bytes: 3 * GB,
  writes: [1, 2, 3, 4, 5, 6, 7].map((n) => ({ day: `2026-12-2${n}`, bytes: n * GB })),
};

describe("PromptDiskTab", () => {
  it("shows the budget, the week's writes and each saved prompt by name", () => {
    render(<PromptDiskTab disk={DISK} failed={false} now={NOW} />);
    expect(screen.getByText("8.0 GB")).toBeInTheDocument();
    expect(screen.getByText(/of the 32 GB SSD budget · 5 saved/)).toBeInTheDocument();
    expect(screen.getByText(/Current prompts 3.0 GB/)).toBeInTheDocument();
    expect(screen.getByText(/Older versions 5.0 GB/)).toBeInTheDocument();
    // Today is the week's last day.
    expect(screen.getByText("7.0 GB")).toBeInTheDocument();
    expect(screen.getByText(/today · 4.0 GB a day over the last week/)).toBeInTheDocument();
    expect(screen.getByText("62.6k tokens · saved 1 h ago · used 3 min ago")).toBeInTheDocument();
    expect(screen.getByText("Teacher")).toBeInTheDocument();
    expect(screen.getByText("jerv, an earlier prompt")).toBeInTheDocument();
    expect(screen.getByText(/not used since/)).toBeInTheDocument();
    expect(screen.getByText("2 more")).toBeInTheDocument();
    expect(screen.getByText(/never the turns after it/)).toBeInTheDocument();
  });

  it("says why nothing is listed, and still charts the writes", () => {
    render(
      <PromptDiskTab
        disk={{ ...DISK, status: "not_loaded", prompts: [], older: [], other_count: 0 }}
        failed={false}
        now={NOW}
      />,
    );
    expect(screen.getByText(/only while the model is loaded/)).toBeInTheDocument();
    expect(screen.getByText("Written to the SSD")).toBeInTheDocument();
    expect(screen.queryByText(/Current prompts/)).toBeNull();
  });

  it("waits, then says when the box didn't answer", () => {
    const { rerender } = render(<PromptDiskTab disk={null} failed={false} />);
    expect(screen.getByText("Reading the SSD…")).toBeInTheDocument();
    rerender(<PromptDiskTab disk={null} failed />);
    expect(screen.getByText("The box didn't answer.")).toBeInTheDocument();
  });
});

describe("PromptDiskLine", () => {
  it("puts the SSD budget and today's writes under the RAM checkpoints", () => {
    render(<PromptDiskLine disk={DISK} />);
    expect(screen.getByText("Starting prompts on the SSD")).toBeInTheDocument();
    expect(screen.getByText("8.0 GB of 32 GB")).toBeInTheDocument();
    expect(screen.getByText(/7.0 GB written today, 4.0 GB a day this week/)).toBeInTheDocument();
  });

  it("shows nothing for a model with no disk tier, or before the read lands", () => {
    const { container, rerender } = render(
      <PromptDiskLine disk={{ ...DISK, status: "no_disk_tier" }} />,
    );
    expect(container).toBeEmptyDOMElement();
    rerender(<PromptDiskLine disk={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("ContextSheet's Disk cache tab", () => {
  const view: SessionContextView = {
    model: {
      label: "Qwen4 35B-A3B",
      model_id: "qwen4-gufo",
      engine: "Gufo",
      reasoning_effort: "high",
    },
    pool: null,
  };

  it("reads the chat's model's SSD only once the tab is opened", async () => {
    const loadDisk = vi.fn(async () => DISK);
    render(
      <ContextSheet
        sessionId="s"
        usage={{ used: 1, base: 0, window: 1_048_576 }}
        onClose={vi.fn()}
        load={async () => view}
        loadDisk={loadDisk}
      />,
    );
    fireEvent.click(await screen.findByRole("tab", { name: "Disk cache" }));
    expect(await screen.findByText(/of the 32 GB SSD budget/)).toBeInTheDocument();
    expect(loadDisk).toHaveBeenCalledWith("qwen4-gufo");
    fireEvent.click(screen.getByRole("tab", { name: "Live pool" }));
    expect(screen.queryByText(/of the 32 GB SSD budget/)).toBeNull();
  });

  it("has no tabs on a cloud route", async () => {
    render(
      <ContextSheet
        sessionId="s"
        usage={{ used: 1, base: 0, window: 128_000 }}
        onClose={vi.fn()}
        load={async () => ({
          model: { label: "Qwen4 35B-A3B", model_id: null, engine: null, reasoning_effort: null },
          pool: null,
        })}
      />,
    );
    await screen.findByText(/Qwen4 35B-A3B/);
    expect(screen.queryByRole("tab")).toBeNull();
  });
});
