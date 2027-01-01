import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import {
  HelperLanes,
  HelperStartMarker,
  PinnedHelperMarkers,
  crewGist,
  deskPlaces,
  isCrewFan,
  laneFile,
  laneLine,
  lanesAnchor,
  plain,
  shortAgo,
  stepFile,
} from "./HelperLanes";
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

  it("shows a builder's render waiting its turn or rendering, over its last step", () => {
    const c = child({
      childId: "a",
      persona: "builder",
      activity: "Queued 2nd for a render",
      liveTrace: [{ kind: "tool", name: "web_search", arg: "fox photos", ok: true }],
    } as Partial<SubagentChild> & { childId: string });
    expect(laneLine(c)).toBe("Queued 2nd for a render");
  });

  it("shows what the crew said: a question, a finding, jerv's direction", () => {
    const said = (name: string, arg: string) =>
      laneLine(
        child({
          childId: "a",
          liveTrace: [{ kind: "tool", name, arg, ok: true }],
        } as Partial<SubagentChild> & { childId: string }),
      );
    expect(said("ask_jerv", "Indoor too?")).toBe("Asked jerv · Indoor too?");
    expect(said("report_progress", "9.58 s")).toBe("Shared · 9.58 s");
    expect(said("tell_helper", "skip it")).toBe("Told a helper · skip it");
    expect(said("message_helper", "Outdoor only.")).toBe("jerv says · Outdoor only.");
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
    // No phase yet reads as waiting, as the accordion reads it.
    expect(laneLine(child({ childId: "a", phase: "" }))).toBe("Waiting to start");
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
    expect(screen.getByRole("button", { name: /Security, helper, done/ })).toBeInTheDocument();
  });

  it("opens the full accordion on a tap and goes back to lanes", () => {
    render(<HelperLanes fan={fan(kids)} running />);
    fireEvent.click(screen.getByRole("button", { name: /Pricing/ }));
    expect(screen.getByText(/3 agents/)).toBeInTheDocument();
    fireEvent.click(screen.getByText("Show as lanes"));
    expect(screen.getByRole("region", { name: "Helpers" })).toBeInTheDocument();
  });

  it("opens the helper's own chat on a tap when there is one", () => {
    const onOpen = vi.fn();
    render(<HelperLanes fan={fan(kids)} running onOpen={onOpen} />);
    fireEvent.click(screen.getByRole("button", { name: /Security, helper, done\. Open its chat/ }));
    expect(onOpen).toHaveBeenCalledWith("b");
    expect(screen.queryByText("Show as lanes")).not.toBeInTheDocument();
  });

  it("renders nothing for an empty crew", () => {
    const { container } = render(<HelperLanes fan={fan([])} running />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("the crew's desk", () => {
  afterEach(() => vi.restoreAllMocks());
  const desk = (name: string, author: string, updated_at = "2026-12-21T05:00:00Z") => ({
    name,
    size: 1200,
    lines: 3,
    version: 1,
    updated_at,
    author,
  });

  it("shows no desk row until something is on the desk", async () => {
    const list = vi.spyOn(api, "listPad").mockResolvedValue([desk("notes.md", "jerv")]);
    render(<HelperLanes fan={fan([child({ childId: "a" })])} running chatId="chat1" />);
    await waitFor(() => expect(list).toHaveBeenCalledWith("chat1"));
    expect(screen.queryByRole("button", { name: /Desk/ })).not.toBeInTheDocument();
  });

  it("reads the desk again when jerv's own desk calls settle", async () => {
    const list = vi.spyOn(api, "listPad").mockResolvedValue([desk("desk/brief.md", "jerv")]);
    const kids = fan([child({ childId: "a" })]);
    const { rerender } = render(<HelperLanes fan={kids} running chatId="chat1" deskMoved={0} />);
    await screen.findByRole("button", { name: /^brief\.md, shared by jerv, / });
    rerender(<HelperLanes fan={kids} running chatId="chat1" deskMoved={1} />);
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
  });

  it("branches each file off the helper it belongs to, and the rest on jerv's line", async () => {
    vi.spyOn(api, "listPad").mockResolvedValue([
      desk("desk/brief.md", "jerv", "2026-12-21T05:00:00Z"),
      desk("desk/specs.csv", "helper:a", "2026-12-21T05:09:00Z"),
      desk("desk/old.md", "jerv", "2026-12-21T04:00:00Z"),
      desk("desk/plan.md", "jerv", "2026-12-21T03:00:00Z"),
    ]);
    vi.spyOn(api, "padVersions").mockResolvedValue([desk("desk/specs.csv", "helper:a")]);
    const read = vi
      .spyOn(api, "readPad")
      .mockResolvedValue({ name: "desk/specs.csv", version: 1, content: "bike,torque\n" });
    const reader = child({
      childId: "b",
      label: "Proof",
      liveTrace: [{ kind: "tool", name: "pad_read", arg: "pad:desk/plan.md", ok: true }],
    });
    const { container } = render(
      <HelperLanes
        fan={fan([child({ childId: "a", label: "Specs" }), reader])}
        running
        chatId="chat1"
      />,
    );
    // A helper's own file sits under it, with no "from" since it is the helper's.
    const own = await screen.findByRole("button", { name: /^specs\.csv, .+\. Read it$/ });
    expect(own.getAttribute("aria-label")).not.toContain("from");
    const items = container.querySelectorAll(".fb-hl-item");
    expect(items[0]?.textContent).toContain("specs.csv");
    // A file jerv shared shows under the helper that read it, saying where it came from.
    expect(items[1]?.textContent).toContain("plan.md");
    expect(screen.getByRole("button", { name: /^plan\.md, from jerv, / })).toBeInTheDocument();
    // What nobody holds or read stays on jerv's line, newest first, the rest behind +N.
    expect(
      screen.getByRole("button", { name: /^brief\.md, shared by jerv, / }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "+1 more, desk of 4 files. Open the desk" }).textContent,
    ).toBe("+1 · Desk · 4 ›");
    fireEvent.click(own);
    await waitFor(() =>
      expect(read).toHaveBeenCalledWith("chat1", "desk/specs.csv", undefined, undefined),
    );
    fireEvent.click(screen.getByRole("button", { name: "‹ Desk" }));
    expect(screen.getByText("4 of 16 files · 4.8 KB")).toBeInTheDocument();
  });

  it("shows a helper's newest file and unfolds the rest in place", async () => {
    vi.spyOn(api, "listPad").mockResolvedValue([
      desk("desk/a.md", "helper:a", "2026-12-21T05:03:00Z"),
      desk("desk/b.md", "helper:a", "2026-12-21T05:02:00Z"),
      desk("desk/c.md", "helper:a", "2026-12-21T05:01:00Z"),
    ]);
    render(<HelperLanes fan={fan([child({ childId: "a", label: "Specs" })])} running chatId="c" />);
    await screen.findByText("a.md");
    expect(screen.queryByText("b.md")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "2 more of Specs's files. Show them" }));
    expect(screen.getByText("b.md")).toBeInTheDocument();
    expect(screen.getByText("c.md")).toBeInTheDocument();
    const less = screen.getByRole("button", { name: "Show only Specs's newest file" });
    expect(document.activeElement).toBe(less);
    fireEvent.click(less);
    expect(screen.queryByText("c.md")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "2 more of Specs's files. Show them" }),
    );
    // Nothing is left for jerv's own line, which still names the desk and opens it.
    expect(screen.queryByText(/shared$/)).not.toBeInTheDocument();
    const all = screen.getByRole("button", { name: "desk of 3 files. Open the desk" });
    expect(all.textContent).toBe("3 files ›");
    fireEvent.click(all);
    expect(screen.getByText("3 of 16 files · 3.6 KB")).toBeInTheDocument();
  });

  it("shows a file the whole crew read once, on jerv's line, with how many read it", async () => {
    vi.spyOn(api, "listPad").mockResolvedValue([desk("desk/page.html", "jerv")]);
    const reads = [{ kind: "tool" as const, name: "pad_read", arg: "desk/page.html", ok: true }];
    const { container } = render(
      <HelperLanes
        fan={fan([
          child({ childId: "a", persona: "builder", liveTrace: reads }),
          child({ childId: "b", persona: "builder", liveTrace: reads }),
          child({ childId: "c", persona: "builder", phase: "queued" }),
        ])}
        running
        chatId="c"
      />,
    );
    await screen.findByRole("button", { name: /^page\.html, shared by jerv, / });
    expect(container.querySelectorAll(".fb-hl-item .fb-hl-fl")).toHaveLength(0);
    expect(container.querySelector(".fb-hl-desk-by")?.textContent).toContain("read by 2");
  });

  it("leads jerv's line with the file the crew shares, ahead of a newer unread one", () => {
    const reads = [{ kind: "tool" as const, name: "pad_read", arg: "desk/page.html", ok: true }];
    const { loose, readBy } = deskPlaces(
      [
        desk("desk/page.html", "jerv", "2026-12-21T05:00:00Z"),
        desk("desk/notes.md", "jerv", "2026-12-21T05:09:00Z"),
      ],
      [child({ childId: "a", liveTrace: reads }), child({ childId: "b", liveTrace: reads })],
    );
    expect(loose.map((f) => f.name)).toEqual(["desk/page.html", "desk/notes.md"]);
    expect(readBy.get("desk/page.html")).toBe(2);
  });

  it("opens the desk with who saved each file, by the helper's label", async () => {
    vi.spyOn(api, "listPad").mockResolvedValue([
      desk("notes.md", "jerv"),
      desk("desk/specs.csv", "helper:a"),
      desk("desk/brief.md", "jerv"),
      desk("desk/more.md", "owner"),
    ]);
    vi.spyOn(api, "padVersions").mockResolvedValue([desk("desk/specs.csv", "helper:a")]);
    const read = vi
      .spyOn(api, "readPad")
      .mockResolvedValue({ name: "desk/specs.csv", version: 1, content: "bike,torque\n" });
    render(
      <HelperLanes fan={fan([child({ childId: "a", label: "Specs" })])} running chatId="chat1" />,
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "+1 more, desk of 3 files. Open the desk" }),
    );
    const sheet = within(screen.getByRole("dialog", { name: "Desk" }));
    expect(sheet.getByText("3 of 16 files · 3.6 KB")).toBeInTheDocument();
    expect(sheet.getByText(/by Specs/)).toBeInTheDocument();
    expect(sheet.getByText(/shared by jerv/)).toBeInTheDocument();
    // jerv's own pad files never show on the desk.
    expect(screen.queryByText("notes.md")).not.toBeInTheDocument();
    fireEvent.click(sheet.getByText("specs.csv"));
    await waitFor(() =>
      expect(read).toHaveBeenCalledWith("chat1", "desk/specs.csv", undefined, undefined),
    );
  });

  it("names a file the owner shared as theirs", async () => {
    vi.spyOn(api, "listPad").mockResolvedValue([desk("desk/mine.md", "owner")]);
    render(<HelperLanes fan={fan([child({ childId: "a" })])} running chatId="chat1" />);
    expect(await screen.findByText("You shared")).toBeInTheDocument();
  });

  it("places files by owner, then by a helper's good reads, newest first", () => {
    const kids = [
      child({
        childId: "r",
        liveTrace: [
          { kind: "tool", name: "pad_read", arg: "desk:plan.md", ok: true },
          { kind: "tool", name: "pad_read", arg: "desk/plan.md", ok: true },
          { kind: "tool", name: "pad_read", arg: "desk/bad.md", ok: false },
        ],
      }),
      child({ childId: "b", persona: "builder" }),
    ];
    const files = [
      desk("desk/plan.md", "jerv", "2026-12-21T05:00:00Z"),
      desk("desk/bad.md", "jerv", "2026-12-21T05:00:00Z"),
      desk("desk/page.html", "builder:b", "2026-12-21T05:01:00Z"),
      desk("desk/notes.md", "reviewer:r", "2026-12-21T05:02:00Z"),
      desk("desk/gone.md", "helper:x", "2026-12-21T05:00:00Z"),
      desk("mine.md", "jerv"),
    ];
    const { byChild, loose } = deskPlaces(files, kids);
    // Read twice under its old and new prefix, it still shows once.
    expect(byChild.get("r")?.map((f) => f.name)).toEqual(["desk/notes.md", "desk/plan.md"]);
    expect(byChild.get("b")?.map((f) => f.name)).toEqual(["desk/page.html"]);
    // A failed read places nothing. Another crew's file none of this one read stays off its line
    // (owner 2027-01-01: an earlier set's file repeated on every set after it).
    expect(loose.map((f) => f.name)).toEqual(["desk/bad.md"]);
    expect(files[0]?.name).toBe("desk/plan.md");
    expect(stepFile("pad:desk/a.md")).toBe("desk/a.md");
    expect(stepFile("notes.md")).toBe("");
  });

  it("ages a file in a few characters", () => {
    const now = Date.parse("2026-12-21T12:00:00Z");
    expect(shortAgo("2026-12-21T11:59:40Z", now)).toBe("now");
    expect(shortAgo("2026-12-21T11:56:00Z", now)).toBe("4m");
    expect(shortAgo("2026-12-21T09:00:00Z", now)).toBe("3h");
    expect(shortAgo("2026-12-18T12:00:00Z", now)).toBe("3d");
    expect(shortAgo("not a time", now)).toBe("now");
  });
});

describe("the rail", () => {
  it("shows a helper still waiting for a slot as waiting, not working", () => {
    const { container } = render(
      <HelperLanes
        fan={fan([child({ childId: "q", persona: "builder", label: "B3", phase: "queued" })])}
        running
        onOpen={vi.fn()}
      />,
    );
    const lane = screen.getByRole("button", { name: "B3, builder, waiting. Open its chat" });
    expect(lane.className).toContain("wait");
    expect(lane.textContent).toContain("Waiting to start");
    expect(lane.querySelector(".fb-hl-st")?.textContent).toBe("waiting");
    expect(container.querySelector(".fb-hl-g.wait")).not.toBeNull();
  });

  it("reads a summary as plain text, without markdown marks", () => {
    const c = child({
      childId: "a",
      status: "done",
      summary: "Review written to **`pad:desk/review-a.md`**.\n## Summary for jerv",
    });
    expect(laneLine(c)).toBe("Review written to desk/review-a.md. Summary for jerv");
    expect(plain("__a__ `b`")).toBe("a b");
    expect(plain("__a__ and __b__")).toBe("a and b");
    // A dunder name and a leading issue number are not markdown.
    expect(plain("edited __init__.py")).toBe("edited __init__.py");
    expect(plain("#3157 merged")).toBe("#3157 merged");
  });

  it("names the file a builder is on only until its own row shows it", async () => {
    vi.spyOn(api, "listPad").mockResolvedValue([
      {
        name: "desk/review-a.md",
        size: 1,
        lines: 1,
        version: 1,
        updated_at: "2026-12-21T05:00:00Z",
        author: "builder:b",
      },
    ]);
    const b = child({
      childId: "b",
      persona: "builder",
      label: "Builder",
      liveTrace: [{ kind: "tool", name: "pad_write", arg: "desk/review-a.md", ok: true }],
    });
    const { container } = render(<HelperLanes fan={fan([b])} running chatId="c" />);
    expect(container.querySelector(".fb-hl-file")?.textContent).toBe("desk/review-a.md");
    await screen.findByText("review-a.md");
    expect(container.querySelector(".fb-hl-file")).toBeNull();
    vi.restoreAllMocks();
  });

  it("shuts to nothing under the reply, and its start marker opens it again", () => {
    const kids = [child({ childId: "a" }), child({ childId: "b", status: "done" })];
    const f = fan(kids);
    const { container } = render(
      <>
        <HelperStartMarker fan={f} callId="c1" />
        <HelperLanes fan={f} anchor={lanesAnchor("c1")} running />
      </>,
    );
    const marker = () => screen.getByRole("button", { name: /^2 helpers working/ });
    // Open, a press only scrolls to it, so it isn't a toggle yet.
    expect(marker()).not.toHaveAttribute("aria-expanded");
    const hide = screen.getByRole("button", { name: /^Hide the helpers/ });
    hide.focus();
    fireEvent.click(hide);
    // Nothing of the tray is left: no lanes, no gist line, no grab bar.
    expect(container.querySelector(".fb-hl")).toBeNull();
    expect(container.querySelector(".fb-hl-folded")).toBeNull();
    expect(container.querySelector(".fb-hl-handle")).toBeNull();
    expect(container.querySelector(`#${lanesAnchor("c1")}`)).toHaveClass("fb-hl-shut");
    // The marker says so, and takes the focus the gone control had (from the keyboard; a tap
    // leaves focus be, since focusing the marker would scroll the reader up to it).
    expect(marker()).toHaveAttribute("aria-expanded", "false");
    expect(marker()).toHaveAccessibleName("2 helpers working, 1 of 2 done. Show the helpers");
    expect(marker().textContent).toContain("Show ↓");
    expect(document.activeElement).toBe(marker());
    fireEvent.click(marker());
    expect(container.querySelectorAll(".fb-hl-lane")).toHaveLength(2);
    // Opening eases the lanes in; only an open, never a mount.
    const tray = container.querySelector(".fb-hl") as HTMLElement;
    expect(tray).toHaveClass("slid");
    fireEvent.animationEnd(tray.querySelector(".fb-hl-lanes") as HTMLElement);
    expect(tray).not.toHaveClass("slid");
    expect(marker().textContent).toContain("Live below ↓");
    // A tap shuts it without pulling focus up to the marker, though a tap focuses what it hits.
    const strip = screen.getByRole("button", { name: /^Hide the helpers/ });
    strip.focus();
    fireEvent.click(strip, { detail: 1 });
    expect(container.querySelector(".fb-hl")).toBeNull();
    expect(document.activeElement).not.toBe(marker());
  });

  it("falls back to the gist line if its marker leaves while it is shut", () => {
    const f = fan([child({ childId: "a" })]);
    const both = (marker: boolean) => (
      <>
        {marker && <HelperStartMarker fan={f} callId="c2" />}
        <HelperLanes fan={f} anchor={lanesAnchor("c2")} running />
      </>
    );
    const { container, rerender } = render(both(true));
    fireEvent.click(screen.getByRole("button", { name: /^Hide the helpers/ }));
    expect(container.querySelector(".fb-hl-shut")).not.toBeNull();
    rerender(both(false));
    expect(screen.getByRole("button", { name: /Show the helpers$/ })).toBeVisible();
  });

  it("keeps the one-line gist when no start marker can open it again", () => {
    const kids = [
      child({ childId: "a", persona: "builder", status: "done", phase: "end_turn" }),
      child({ childId: "b", persona: "builder" }),
      child({ childId: "c", persona: "builder", phase: "queued" }),
    ];
    const { container } = render(<HelperLanes fan={fan(kids)} running />);
    expect(container.querySelector(".fb-hl")).not.toHaveClass("slid");
    const hide = screen.getByRole("button", { name: /^Hide the helpers/ });
    hide.focus();
    fireEvent.click(hide);
    expect(container.querySelectorAll(".fb-hl-lane")).toHaveLength(0);
    const line = screen.getByRole("button", {
      name: "3 builders · 1 working · 1 waiting · 1 done. Show the helpers",
    });
    expect(document.activeElement).toBe(line);
    fireEvent.click(line);
    expect(container.querySelectorAll(".fb-hl-lane")).toHaveLength(3);
    expect(document.activeElement).toBe(container.querySelector(".fb-hl-fold"));
  });

  it("slides the tray shut from its grab bar, by tap or drag up", () => {
    const kids = [child({ childId: "a" }), child({ childId: "b", status: "done" })];
    const { container } = render(<HelperLanes fan={fan(kids)} running />);
    // Pointer-only: the fold strip carries it for the keyboard.
    const bar = () => container.querySelector(".fb-hl-handle") as HTMLElement;
    const open = () => screen.getByRole("button", { name: /Show the helpers$/ });
    expect(bar()).toHaveAttribute("aria-hidden", "true");
    expect(bar()).toHaveAttribute("tabindex", "-1");
    fireEvent.click(bar());
    expect(container.querySelectorAll(".fb-hl-lane")).toHaveLength(0);
    fireEvent.click(open());
    // A drag down goes nowhere, and the click it ends in doesn't shut it either.
    fireEvent.pointerDown(bar(), { clientY: 100 });
    fireEvent.pointerUp(bar(), { clientY: 140 });
    fireEvent.click(bar());
    expect(container.querySelectorAll(".fb-hl-lane")).toHaveLength(2);
    // A drag up shuts it, and the bar goes with the tray.
    fireEvent.pointerDown(bar(), { clientY: 140 });
    fireEvent.pointerUp(bar(), { clientY: 100 });
    expect(bar()).toBeNull();
    expect(container.querySelectorAll(".fb-hl-lane")).toHaveLength(0);
    fireEvent.click(open());
    // A drag whose click never comes (some phones send none) doesn't swallow the next tap.
    fireEvent.pointerDown(bar(), { clientY: 100 });
    fireEvent.pointerUp(bar(), { clientY: 140 });
    fireEvent.pointerDown(bar(), { clientY: 100 });
    fireEvent.pointerUp(bar(), { clientY: 104 });
    fireEvent.click(bar());
    expect(container.querySelectorAll(".fb-hl-lane")).toHaveLength(0);
  });

  it("sums a mixed crew as helpers, with the desk", () => {
    const kids = [
      child({ childId: "a", persona: "builder", status: "failed" }),
      child({ childId: "b" }),
    ];
    expect(crewGist(kids, 4)).toBe("2 helpers · 1 working · 1 failed · Desk 4");
  });
});

describe("builder lanes", () => {
  it("marks each lane's role and names the desk file a builder is on", () => {
    const builder = child({
      childId: "b",
      persona: "builder",
      label: "Page",
      step: 56,
      liveTrace: [
        { kind: "tool", name: "pad_write", arg: "desk/ebikes.html", ok: true },
        { kind: "tool", name: "pad_edit", arg: "desk/broken.html", ok: false },
        { kind: "tool", name: "canvas", arg: "", ok: true },
      ],
    });
    const helper = child({ childId: "h", label: "Specs" });
    render(<HelperLanes fan={fan([helper, builder])} running onOpen={vi.fn()} />);
    const lane = screen.getByRole("button", {
      name: "Page, builder, researching, on desk/ebikes.html. Open its chat",
    });
    expect(lane.className).toContain("bld");
    expect(lane.textContent).toContain("desk/ebikes.html");
    expect(lane.textContent).not.toContain("broken");
    // Halfway through a builder's 112 steps, not past a helper's 42.
    const bar = lane.querySelector(".fb-hl-pr i") as HTMLElement;
    expect(bar.style.width).toBe("50%");
    expect(screen.getByRole("button", { name: /^Specs, helper, / }).className).not.toContain("bld");
  });

  it("marks a reviewer's lane as a reviewer, in a helper's color, saying it is looking", () => {
    const reviewer = child({
      childId: "r",
      persona: "reviewer",
      label: "Proof",
      liveTrace: [{ kind: "tool", name: "view_images", arg: "", ok: true }],
    });
    render(<HelperLanes fan={fan([reviewer])} running onOpen={vi.fn()} />);
    const lane = screen.getByRole("button", { name: /^Proof, reviewer, / });
    expect(lane.className).not.toContain("bld");
    expect(lane.querySelector(".fb-hl-role")?.textContent).toBe("reviewer");
  });

  it("names no file once the builder deleted it", () => {
    const c = child({
      childId: "b",
      persona: "builder",
      liveTrace: [
        { kind: "tool", name: "pad_write", arg: "desk/a.html", ok: true },
        { kind: "tool", name: "pad_delete", arg: "desk/a.html", ok: true },
      ],
    });
    expect(laneFile(c)).toBe("");
  });
});

describe("HelperStartMarker", () => {
  it("counts the crew, colors a segment per helper, and scrolls to the lanes", () => {
    const f = fan([
      child({ childId: "a", status: "done" }),
      child({ childId: "b" }),
      child({ childId: "c", status: "failed" }),
    ]);
    const lanes = document.createElement("div");
    lanes.id = "fb-hl-c1";
    const scroll = vi.fn();
    lanes.scrollIntoView = scroll;
    document.body.appendChild(lanes);
    const { container } = render(<HelperStartMarker fan={f} callId="c1" />);
    const btn = screen.getByRole("button", {
      name: "3 helpers working, 2 of 3 done. Show their live work below",
    });
    expect(btn.textContent).toContain("· 2 done");
    expect([...container.querySelectorAll(".fb-hsm-segs i")].map((i) => i.className)).toEqual([
      "done",
      "running",
      "failed",
    ]);
    fireEvent.click(btn);
    expect(scroll).toHaveBeenCalledWith({ behavior: "smooth", block: "nearest" });
    lanes.remove();
  });

  it("reads finished once every helper ended, and shows nothing for an empty crew", () => {
    const { container, rerender } = render(
      <HelperStartMarker fan={fan([child({ childId: "a", status: "done" })])} callId="c1" />,
    );
    expect(container.textContent).toContain("1 helper finished");
    expect(container.textContent).toContain("Below ↓");
    expect(container.textContent).not.toContain("Live below");
    expect(container.querySelector(".fb-hsm-dot.done")).not.toBeNull();
    rerender(<HelperStartMarker fan={fan([])} callId="c1" />);
    expect(container.querySelector(".fb-hsm")).toBeNull();
  });
});

describe("PinnedHelperMarkers", () => {
  function box(el: Element, top: number, bottom: number): void {
    el.getBoundingClientRect = () => ({ top, bottom }) as DOMRect;
  }
  // A chat whose top edge sits at 100px, holding the marker and the lanes at the given bottoms.
  function chatWith(markerBottom: number, lanesBottom: number): HTMLElement {
    const chat = document.createElement("main");
    box(chat, 100, 800);
    const marker = document.createElement("button");
    marker.dataset.hsm = "c1";
    box(marker, markerBottom - 40, markerBottom);
    const lanes = document.createElement("section");
    lanes.id = "fb-hl-c1";
    box(lanes, lanesBottom - 120, lanesBottom);
    chat.append(marker, lanes);
    document.body.appendChild(chat);
    return chat;
  }
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = "";
  });

  it("pins the marker once it and the lanes are above the chat, and lets go on scroll back", () => {
    const chat = chatWith(60, 90);
    const crews = [
      {
        fan: fan([child({ childId: "a" }), child({ childId: "b", status: "done" })]),
        callId: "c1",
      },
    ];
    const { container } = render(<PinnedHelperMarkers chat={chat} crews={crews} />);
    const pinned = screen.getByRole("button", {
      name: "2 helpers working, 1 of 2 done. Show their live work",
    });
    expect(pinned.textContent).toContain("Live above ↑");
    expect(pinned.hasAttribute("data-hsm")).toBe(false);

    const marker = chat.querySelector("[data-hsm]") as HTMLElement;
    box(marker, 300, 340);
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      cb(0);
      return 1;
    });
    act(() => {
      chat.dispatchEvent(new Event("scroll"));
    });
    expect(container.querySelector(".fb-hsm-pin")).toBeNull();
  });

  it("stays out while the lanes are still on screen", () => {
    const chat = chatWith(60, 400);
    const crews = [{ fan: fan([child({ childId: "a" })]), callId: "c1" }];
    const { container } = render(<PinnedHelperMarkers chat={chat} crews={crews} />);
    expect(container.querySelector(".fb-hsm-pin")).toBeNull();
  });

  it("lets go once every helper has ended", () => {
    const chat = chatWith(60, 90);
    const working = [{ fan: fan([child({ childId: "a" })]), callId: "c1" }];
    const { container, rerender } = render(<PinnedHelperMarkers chat={chat} crews={working} />);
    expect(container.querySelector(".fb-hsm-pin")).not.toBeNull();
    const ended = [{ fan: fan([child({ childId: "a", status: "done" })]), callId: "c1" }];
    rerender(<PinnedHelperMarkers chat={chat} crews={ended} />);
    expect(container.querySelector(".fb-hsm-pin")).toBeNull();
  });

  it("pins nothing for a crew with no marker in the answer", () => {
    const chat = document.createElement("main");
    box(chat, 100, 800);
    document.body.appendChild(chat);
    const crews = [{ fan: fan([child({ childId: "a" })]), callId: "c1" }];
    const { container } = render(<PinnedHelperMarkers chat={chat} crews={crews} />);
    expect(container.querySelector(".fb-hsm-pin")).toBeNull();
  });
});
