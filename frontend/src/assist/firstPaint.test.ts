import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it } from "vitest";
import { ASSIST_PATH } from "./AssistApp";

// The class has to be on before the first paint, so it is set by index.html's own script,
// not by React: mounted later, the sheet's first frame was the app's dark background.
const html = readFileSync("index.html", "utf8");
const inline = /<script>([\s\S]*?)<\/script>/.exec(html)?.[1] ?? "";

describe("index.html before the first paint", () => {
  afterEach(() => {
    document.documentElement.classList.remove("assist-root");
    window.history.replaceState(null, "", "/");
  });

  it("makes the assistant sheet's page see-through from the start", () => {
    window.history.replaceState(null, "", ASSIST_PATH);
    new Function(inline)();
    expect(document.documentElement.classList.contains("assist-root")).toBe(true);
  });

  it("leaves every other page on the app's own background", () => {
    window.history.replaceState(null, "", "/chat");
    new Function(inline)();
    expect(document.documentElement.classList.contains("assist-root")).toBe(false);
  });
});
