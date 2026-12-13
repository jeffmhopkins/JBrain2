import { describe, expect, it } from "vitest";
import { inlineScripts } from "./vncInline";

describe("the viewer page's inlining", () => {
  it("puts each module script's code in the page, escaped", () => {
    const html =
      '<head><script type="module" crossorigin src="/assets/coder-vnc-1.js"></script></head>';
    const out = inlineScripts(html, { "assets/coder-vnc-1.js": 'a("</script>")' });
    expect(out).toBe('<head><script type="module">a("<\\/script>")</script></head>');
  });

  it("refuses a script it has no code for", () => {
    const html = '<script type="module" crossorigin src="/assets/x.js"></script>';
    expect(() => inlineScripts(html, {})).toThrow(/no chunk/);
  });

  it("refuses a page that would still fetch", () => {
    expect(() => inlineScripts("<p></p>", { "assets/a.js": "x" })).toThrow(/not inlined/);
    const tagged = '<script type="module" src="/assets/a.js"></script>';
    expect(() => inlineScripts(tagged, {})).toThrow(/by URL/);
    expect(() => inlineScripts('<link rel="stylesheet" href="/a.css">', {})).toThrow(/by URL/);
  });
});
