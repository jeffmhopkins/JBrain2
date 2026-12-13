// The desktop viewer page's inlining (vite.vnc.config.ts), apart from the config so a test
// can load it without vite.

/** `html` with each module script that names one of `chunks` replaced by the chunk's code.
 * Throws unless every chunk went in and no script or stylesheet is left loading by URL: a
 * page that still fetches would be refused on the owner site. */
export function inlineScripts(html: string, chunks: Record<string, string>): string {
  const used = new Set<string>();
  const out = html.replace(
    /<script type="module" crossorigin src="\/([^"]+)"><\/script>/g,
    (tag, file: string) => {
      const code = chunks[file];
      if (code === undefined) throw new Error(`coder-vnc: no chunk for ${file} (${tag})`);
      used.add(file);
      // `</script` inside the code would end the element early.
      return `<script type="module">${code.replace(/<\/script/gi, "<\\/script")}</script>`;
    },
  );
  const left = Object.keys(chunks).filter((file) => !used.has(file));
  if (left.length > 0) throw new Error(`coder-vnc: not inlined: ${left.join(", ")}`);
  if (/<script[^>]*\ssrc=|<link[^>]*rel="(stylesheet|modulepreload)"/.test(out)) {
    throw new Error("coder-vnc: the page still loads something by URL");
  }
  return out;
}
