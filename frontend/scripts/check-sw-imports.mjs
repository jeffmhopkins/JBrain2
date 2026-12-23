// After the build: every script the service worker imports must be in dist. A missing one is
// answered with index.html by Caddy's SPA fallback, and Workbox then installs a worker with no
// precache, silently (frontend/src/sw/worker.ts).
import { existsSync, readFileSync } from "node:fs";

const sw = readFileSync("dist/sw.js", "utf8");
const call = /importScripts\(([^)]*)\)/g;
const missing = [];
for (const [, args] of sw.matchAll(call)) {
  for (const [, path] of args.matchAll(/"(\/[^"]+)"/g)) {
    if (!existsSync(`dist${path}`)) missing.push(path);
  }
}
if (missing.length) {
  console.error(`sw.js imports scripts the build did not make: ${missing.join(", ")}`);
  process.exit(1);
}
