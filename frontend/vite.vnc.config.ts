// The Coder desktop viewer (coder-vnc.html), built on its own after the app, into the same
// dist, as ONE self-contained page: its script is inlined. The page runs with an opaque
// origin (Caddy's `sandbox` CSP and the PWA's sandboxed frame), so any script it loaded by
// URL would be an uncredentialed cross-origin fetch, which carries no client certificate,
// and the owner site refuses every request without one. Inline, nothing is fetched.

import { type Plugin, defineConfig } from "vite";

/** `html` with each module script that names one of `chunks` replaced by the chunk's code. */
export function inlineScripts(html: string, chunks: Record<string, string>): string {
  return html.replace(
    /<script type="module" crossorigin src="\/([^"]+)"><\/script>/g,
    (tag, file: string) => {
      const code = chunks[file];
      if (code === undefined) throw new Error(`coder-vnc: no chunk for ${file} (${tag})`);
      // `</script` inside the code would end the element early.
      return `<script type="module">${code.replace(/<\/script/gi, "<\\/script")}</script>`;
    },
  );
}

function inlineViewer(): Plugin {
  return {
    name: "jbrain-inline-viewer",
    enforce: "post",
    generateBundle(_, bundle) {
      const chunks: Record<string, string> = {};
      for (const [file, item] of Object.entries(bundle)) {
        if (item.type === "chunk") chunks[file] = item.code;
      }
      const page = bundle["coder-vnc.html"];
      if (page === undefined || page.type !== "asset") throw new Error("coder-vnc: no page");
      page.source = inlineScripts(String(page.source), chunks);
      for (const file of Object.keys(chunks)) delete bundle[file];
    },
  };
}

export default defineConfig({
  // The app's build already copied public/.
  publicDir: false,
  build: {
    emptyOutDir: false,
    modulePreload: false,
    rollupOptions: {
      input: { "coder-vnc": "coder-vnc.html" },
      output: { inlineDynamicImports: true },
    },
  },
  plugins: [inlineViewer()],
});
