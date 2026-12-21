import { describe, expect, it } from "vitest";
import { toolMarks } from "./toolMarks";
import type { ToolActivity } from "./transcript";

function tool(id: string, name: string, textOffset?: number, result?: string): ToolActivity {
  return {
    id,
    name,
    ok: true,
    ...(textOffset === undefined ? {} : { textOffset }),
    ...(result ? { result } : {}),
  };
}

describe("toolMarks", () => {
  it("marks each point the model stopped to use a tool, by its label", () => {
    const marks = toolMarks([tool("a", "web_fetch", 12), tool("b", "clock", 30)], 50);
    expect(marks.map((m) => [m.offset, m.label, m.ids])).toEqual([
      [12, "Read a web page", ["a"]],
      [30, "clock", ["b"]],
    ]);
  });

  it("gives no mark at the start or without an offset, but marks the latest tool at the end", () => {
    const marks = toolMarks(
      [tool("a", "web_search", 0), tool("b", "web_search", 40), tool("c", "web_search")],
      40,
    );
    expect(marks.map((m) => [m.key, m.offset])).toEqual([["b", 40]]);
    // Past the revealed text (the paced reveal is behind the stream): not yet.
    expect(toolMarks([tool("d", "web_search", 45)], 40)).toEqual([]);
  });

  it("groups consecutive tools at one offset: ×N for the same tool, a count otherwise", () => {
    const marks = toolMarks(
      [
        tool("a", "web_search", 10),
        tool("b", "web_search", 10),
        tool("c", "web_fetch", 20),
        tool("d", "web_search", 20),
        tool("e", "clock", 20),
      ],
      60,
    );
    expect(marks.map((m) => [m.label, m.ids, m.name, m.key])).toEqual([
      ["Searched the web ×2", ["a", "b"], "web_search", "a"],
      ["3 tools used", ["c", "d", "e"], undefined, "c"],
    ]);
  });

  it("adds a browse step's verdict from its result brief", () => {
    const [ok] = toolMarks([tool("a", "browse", 5, "verified · 6 steps")], 20);
    expect(ok?.label).toBe("Browsed a site");
    expect(ok?.brief).toEqual({ text: "verified", ok: true });
    const [bad] = toolMarks([tool("b", "browse", 5, "unverified · 3 steps")], 20);
    expect(bad?.brief).toEqual({ text: "unverified", ok: false });
    // No brief yet (in flight), or not a browse step: just the label.
    expect(toolMarks([tool("c", "browse", 5)], 20)[0]?.brief).toBeUndefined();
    expect(toolMarks([tool("d", "web_fetch", 5, "200 OK")], 20)[0]?.brief).toBeUndefined();
    expect(toolMarks([tool("e", "browse", 5, " · x")], 20)[0]?.brief).toBeUndefined();
  });

  it("names no verdict on a grouped browse", () => {
    const [mark] = toolMarks(
      [tool("a", "browse", 5, "verified · 2 steps"), tool("b", "browse", 5, "verified · 2 steps")],
      20,
    );
    expect(mark?.label).toBe("Browsed a site ×2");
    expect(mark?.brief).toBeUndefined();
  });
});

describe("toolMarks for a Coder turn", () => {
  it("merges marks that land on one spot, and counts commands as a Coder label", () => {
    const tools = [
      tool("a", "coder.execute", 10),
      tool("b", "coder.execute", 20),
      tool("c", "coder.execute", 30),
      tool("d", "coder.read", 40),
    ];
    // Offsets 10 and 20 snap to the same block end; 30 and 40 stand apart.
    const spot = (o: number) => (o <= 20 ? 25 : o);
    const marks = toolMarks(tools, 50, spot);
    expect(marks.map((m) => [m.label, m.offset, m.ids])).toEqual([
      ["Ran 2 commands", 10, ["a", "b"]],
      ["Ran a command", 30, ["c"]],
      ["Read a file", 40, ["d"]],
    ]);
  });

  it("names a todo call for the plan it wrote", () => {
    const todo: ToolActivity = {
      ...tool("t", "coder.other", 5),
      summary: JSON.stringify([{ content: "x", status: "pending", priority: "high" }]),
    };
    expect(toolMarks([todo], 10)[0]?.label).toBe("Updated the plan");
  });

  it("names the desktop's calls for what they did, folding only one action", () => {
    const desk = (id: string, title: string, at: number): ToolActivity => ({
      ...tool(id, "coder.other", at),
      args: { title },
    });
    const spot = (o: number) => (o <= 20 ? 25 : o);
    const marks = toolMarks(
      [desk("a", "desktop_screenshot", 10), desk("b", "desktop_screenshot", 20)],
      50,
      spot,
    );
    expect(marks.map((m) => m.label)).toEqual(["Took 2 screenshots"]);
    expect(toolMarks([desk("c", "desktop_click", 5)], 10)[0]?.label).toBe("Clicked");
    // A click and a screenshot on one spot are two different things, not "Took 2 steps".
    const mixed = toolMarks(
      [desk("d", "desktop_click", 10), desk("e", "desktop_key", 20)],
      50,
      spot,
    );
    expect(mixed.map((m) => m.label)).toEqual(["2 tools used"]);
  });
});

describe("a mark over a call still running", () => {
  it("reads in the present tense", () => {
    const marks = toolMarks([{ id: "a", name: "web_fetch", textOffset: 12 }], 50, undefined, true);
    expect(marks[0]?.label).toBe("Reading a web page");
  });
});
