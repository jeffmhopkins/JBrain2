import { act, render, screen } from "@testing-library/react";
import { type ReactNode, useEffect, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { HOLD_MS, Settle } from "./Settle";

// A row that reads the box as it mounts and draws only once that read is in, the way the
// chat's Reasoning and Shared pads rows do.
function LateRow({ then }: { then?: boolean }): ReactNode {
  const [label, setLabel] = useState<string | null>(null);
  const [second, setSecond] = useState(false);
  useEffect(() => {
    void api.getLlmSettings().then(() => {
      setLabel("Reasoning");
      if (then) void api.getLlmSettings().then(() => setSecond(true));
    });
  }, [then]);
  return (
    <>
      {label && <p>{label}</p>}
      {second && <p>Shared pads</p>}
    </>
  );
}

function answerWhenTold() {
  const waiting: (() => void)[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          waiting.push(() => resolve(new Response("{}", { status: 200 })));
        }),
    ),
  );
  return async () => {
    await act(async () => {
      // The client hands a read to fetch a tick after it is asked for.
      await new Promise((r) => setTimeout(r, 0));
      for (const go of waiting.splice(0)) go();
      await new Promise((r) => setTimeout(r, 10));
    });
  };
}

function pane(): HTMLElement {
  const el = screen.getByText("Static row").parentElement;
  if (!el) throw new Error("no pane");
  return el;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("Settle", () => {
  it("shows at once when nothing it holds reads the box", () => {
    render(
      <Settle>
        <p>Static row</p>
      </Settle>,
    );
    expect(pane()).not.toHaveClass("settling");
    expect(pane()).not.toHaveAttribute("aria-busy");
  });

  it("holds its first paint until a row's read is in, then shows every row at once", async () => {
    const answer = answerWhenTold();
    render(
      <Settle>
        <p>Static row</p>
        <LateRow />
      </Settle>,
    );
    expect(pane()).toHaveClass("settling");
    expect(pane()).toHaveAttribute("aria-busy", "true");
    await answer();
    expect(screen.getByText("Reasoning")).toBeInTheDocument();
    expect(pane()).not.toHaveClass("settling");
  });

  it("waits out a row that reads again off its first answer", async () => {
    const answer = answerWhenTold();
    render(
      <Settle>
        <p>Static row</p>
        <LateRow then />
      </Settle>,
    );
    await answer();
    expect(screen.getByText("Reasoning")).toBeInTheDocument();
    expect(pane()).toHaveClass("settling");
    await answer();
    expect(screen.getByText("Shared pads")).toBeInTheDocument();
    expect(pane()).not.toHaveClass("settling");
  });

  it("never holds past its cap when the box is slow", async () => {
    vi.useFakeTimers();
    answerWhenTold();
    render(
      <Settle>
        <p>Static row</p>
        <LateRow />
      </Settle>,
    );
    expect(pane()).toHaveClass("settling");
    await act(async () => {
      vi.advanceTimersByTime(HOLD_MS);
    });
    expect(pane()).not.toHaveClass("settling");
  });

  it("waits for a row's body to land, not just its headers", async () => {
    let land: () => void = () => {};
    const body = new Promise<unknown>((r) => {
      land = () => r({});
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, status: 200, json: () => body }) as unknown as Response),
    );
    render(
      <Settle>
        <p>Static row</p>
        <LateRow />
      </Settle>,
    );
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(pane()).toHaveClass("settling");
    await act(async () => {
      land();
      await new Promise((r) => setTimeout(r, 10));
    });
    expect(screen.getByText("Reasoning")).toBeInTheDocument();
    expect(pane()).not.toHaveClass("settling");
  });

  it("ignores reads already in flight before it opened", async () => {
    const answer = answerWhenTold();
    void api.getLlmSettings();
    render(
      <Settle>
        <p>Static row</p>
      </Settle>,
    );
    expect(pane()).not.toHaveClass("settling");
    await answer();
  });
});
