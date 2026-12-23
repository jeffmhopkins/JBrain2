// The media cache's service-worker half (src/sw/worker.ts), built after the app into the same dist
// as one classic script: Workbox loads it with `importScripts`, which takes no modules.

import { defineConfig } from "vite";

export default defineConfig({
  publicDir: false,
  build: {
    emptyOutDir: false,
    modulePreload: false,
    lib: {
      entry: "src/sw/worker.ts",
      formats: ["iife"],
      name: "jbrainMediaCache",
      fileName: () => "media-cache-sw.js",
    },
  },
});
