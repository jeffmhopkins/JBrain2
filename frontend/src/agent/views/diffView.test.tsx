import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { DiffView, parseUnifiedDiff } from "./diffView";

const DIFF = `--- a.py
+++ a.py
@@ -41,3 +41,4 @@ def f():
-    while True:
+    for attempt in range(5):
         try:
+            pass
\\ No newline at end of file
`;

describe("parseUnifiedDiff", () => {
  it("numbers lines from the hunk header and drops the file header", () => {
    expect(parseUnifiedDiff(DIFF)).toEqual([
      { kind: "hunk", text: "@@ -41,3 +41,4 @@ def f():" },
      { kind: "del", no: 41, text: "    while True:" },
      { kind: "add", no: 41, text: "    for attempt in range(5):" },
      { kind: "ctx", no: 42, text: "        try:" },
      { kind: "add", no: 43, text: "            pass" },
      { kind: "meta", text: "\\ No newline at end of file" },
    ]);
  });
});

describe("DiffView", () => {
  it("renders the path, the counts and red/green marked lines as text", () => {
    const { container } = render(
      <DiffView
        data={{ path: "src/a.py", diff: DIFF, added: 2, removed: 1, truncated: true }}
        refs={[]}
      />,
    );
    expect(screen.getByText("src/a.py")).toBeInTheDocument();
    expect(screen.getByText("+2")).toBeInTheDocument();
    expect(screen.getByText("−1")).toBeInTheDocument();
    expect(container.querySelectorAll(".cdiff-ln.add")).toHaveLength(2);
    expect(container.querySelectorAll(".cdiff-ln.del")).toHaveLength(1);
    expect(screen.getByText(/rest of this diff was cut/)).toBeInTheDocument();
  });

  it("says why a diff is not shown when it was too large", () => {
    const { container } = render(
      <DiffView
        data={{ path: "big.json", too_large: true, note: "900 lines changed, too large to show" }}
        refs={[]}
      />,
    );
    expect(screen.getByText("900 lines changed, too large to show")).toBeInTheDocument();
    expect(container.querySelector(".cdiff-body")).toBeNull();
  });

  it("holds a long diff's tail behind a tap", () => {
    const long = `@@ -1,500 +1,500 @@\n${Array.from({ length: 500 }, (_, i) => `+l${i}`).join("\n")}`;
    const { container } = render(
      <DiffView data={{ path: "x", diff: long, added: 500, removed: 0 }} refs={[]} />,
    );
    expect(container.querySelectorAll(".cdiff-ln")).toHaveLength(400);
    fireEvent.click(screen.getByText("Show all 501 lines"));
    expect(container.querySelectorAll(".cdiff-ln")).toHaveLength(501);
  });
});
