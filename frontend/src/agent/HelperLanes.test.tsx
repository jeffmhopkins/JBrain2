import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { HelperDock, HelperLanes, crewCounts, isCrewFan, laneLine } from "./HelperLanes";
import type { SubagentFan as Fan, SubagentChild, ToolActivity } from "./transcript";

function child(over: Partial<SubagentChild> & { childId: string }): SubagentChild {
  return {
    persona: "research",
    label: "L",
    depth: 1,
    phase: "researching",
    status: "running",
    ...over,
  };
}

function fan(children: SubagentChild[]): Fan {
  return { children, treeSpent: 0, treeBudget: 0 };
}

function spawn(children: SubagentChild[], result: string): ToolActivity {
  return { id: "c1", name: "spawn_subagent", ok: true, result, fan: fan(children) };
}

describe("laneLine", () => {
  it("shows the newest tool call while running", () => {
    const c = child({
      childId: "a",
      liveTrace: [
        { kind: "reasoning", text: "thinking first" },
        { kind: "tool", id: "t", name: "web_search", arg: "gufo pricing" },
      ],
    } as Partial<SubagentChild> & { childId: string });
    expect(laneLine(c)).toBe("Searching · gufo pricing");
  });

  it("prefers streamed answer text, keeping only its tail", () => {
    const c = child({ childId: "a", liveText: `${"x".repeat(300)} end` });
    const line = laneLine(c);
    expect(line.startsWith("…")).toBe(true);
    expect(line.endsWith("end")).toBe(true);
  });

  it("shows the summary once settled, else the phase", () => {
    expect(laneLine(child({ childId: "a", status: "done", summary: "Found  three\nfacts" }))).toBe(
      "Found three facts",
    );
    expect(laneLine(child({ childId: "a", status: "failed", phase: "error" }))).toBe("error");
    expect(laneLine(child({ childId: "a", phase: "" }))).toBe("queued");
  });
});

describe("isCrewFan", () => {
  it("tells a crew from a fan jerv blocked on", () => {
    const kids = [child({ childId: "a" })];
    expect(isCrewFan(spawn(kids, "3 helpers started"))).toBe(true);
    expect(isCrewFan(spawn(kids, "1 helper started"))).toBe(true);
    expect(isCrewFan(spawn(kids, "3 agents"))).toBe(false);
    expect(isCrewFan({ id: "c2", name: "web_search", ok: true, result: "2 helpers started" })).toBe(
      false,
    );
  });
});

describe("HelperLanes", () => {
  const kids = [
    child({ childId: "a", label: "Pricing", step: 21 }),
    child({
      childId: "b",
      label: "Security",
      status: "done",
      summary: "No CVEs",
      phase: "end_turn",
    }),
    child({ childId: "c", label: "Reviews", status: "failed", phase: "error" }),
  ];

  it("renders a lane per helper with state and a polite summary", () => {
    const { container } = render(<HelperLanes fan={fan(kids)} running />);
    expect(screen.getByText("Pricing")).toBeInTheDocument();
    expect(screen.getByText("No CVEs")).toBeInTheDocument();
    expect(screen.getByText("1 helper running")).toBeInTheDocument();
    expect(container.querySelectorAll(".fb-hl-lane.running")).toHaveLength(1);
    expect(container.querySelectorAll(".fb-hl-lane.done")).toHaveLength(1);
    expect(container.querySelectorAll(".fb-hl-lane.failed")).toHaveLength(1);
    const bar = container.querySelector(".fb-hl-lane.running .fb-hl-pr i") as HTMLElement;
    expect(bar.style.width).toBe("50%");
    expect(screen.getByRole("button", { name: /Security, done/ })).toBeInTheDocument();
  });

  it("opens the full accordion on a tap and goes back to lanes", () => {
    render(<HelperLanes fan={fan(kids)} running />);
    fireEvent.click(screen.getByRole("button", { name: /Pricing/ }));
    expect(screen.getByText(/3 agents/)).toBeInTheDocument();
    fireEvent.click(screen.getByText("Show as lanes"));
    expect(screen.getByRole("region", { name: "Helpers" })).toBeInTheDocument();
  });

  it("folds to one line after the turn and opens the roster", () => {
    const settled = kids.map((c) => ({ ...c, status: c.status === "running" ? "done" : c.status }));
    render(<HelperLanes fan={fan(settled as SubagentChild[])} running={false} />);
    expect(screen.queryByText("Pricing")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /3 helpers · 1 failed/ }));
    expect(screen.getByText("Pricing")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Fold"));
    expect(screen.getByRole("button", { name: /3 helpers · 1 failed/ })).toBeInTheDocument();
  });

  it("renders nothing for an empty crew", () => {
    const { container } = render(<HelperLanes fan={fan([])} running />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("crewCounts and HelperDock", () => {
  it("counts only crew fans", () => {
    const tools = [
      spawn(
        [child({ childId: "a" }), child({ childId: "b", status: "done" })],
        "2 helpers started",
      ),
      spawn([child({ childId: "c" })], "1 agent"),
    ];
    expect(crewCounts(tools)).toEqual({ running: 1, done: 1 });
  });

  it("shows counts and stops the turn", () => {
    const onStop = vi.fn();
    render(<HelperDock running={2} done={1} onStop={onStop} />);
    expect(screen.getByText("2 helpers running · 1 done")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(onStop).toHaveBeenCalledOnce();
  });

  it("hides once no helper is running", () => {
    const { container } = render(<HelperDock running={0} done={3} />);
    expect(container).toBeEmptyDOMElement();
  });
});
