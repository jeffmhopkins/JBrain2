import { describe, expect, it } from "vitest";
import { inlineScripts } from "../../vite.vnc.config";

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
});
