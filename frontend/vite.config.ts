/// <reference types="vitest/config" />
import { execSync } from "node:child_process";
import { env } from "node:process";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { VitePWA } from "vite-plugin-pwa";

// Stamp the build so a running install can be traced back to an exact commit — the only
// reliable way to tell which bundle a cached PWA is actually serving (Device settings → App
// build). The box builds the PWA inside the proxy image from frontend/ alone, with no .git and
// no git, so there the revision comes in as JBRAIN_GIT_SHA (a build arg update-inner.sh
// stamps); a checkout falls back to asking git. Neither: empty, and the build time stands in.
function gitSha(): string {
  const stamped = (env.JBRAIN_GIT_SHA ?? "").trim();
  if (/^[0-9a-f]{7,40}$/i.test(stamped)) return stamped.slice(0, 9);
  try {
    return execSync("git rev-parse --short HEAD", { stdio: ["ignore", "pipe", "ignore"] })
      .toString()
      .trim();
  } catch {
    return "";
  }
}
const BUILD_SHA = gitSha();
const BUILD_TIME = new Date().toISOString();

export default defineConfig({
  // Entries built into one /srv/www: the owner app (index.html) and the owner
  // debug console (debug-console.html, a token-authed standalone page). The
  // Coder desktop viewer (coder-vnc.html) is built after these by vite.vnc.config.ts,
  // as one page with its script inlined.
  // Assets are shared and hash-named, so all pick up a new deploy.
  build: {
    rollupOptions: {
      input: {
        main: "index.html",
        "debug-console": "debug-console.html",
      },
    },
  },
  define: {
    __BUILD_SHA__: JSON.stringify(BUILD_SHA),
    __BUILD_TIME__: JSON.stringify(BUILD_TIME),
  },
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      // The share target's POST handler (public/panel-share-sw.js): Workbox routes only GETs,
      // and a shared photo arrives as a multipart POST the service worker must answer itself.
      workbox: {
        // The media cache (src/sw/worker.ts, MEDIA_CACHE_PLAN C3) answers the box's photo,
        // artifact and music routes from the phone; built by vite.sw.config.ts.
        importScripts: ["/panel-share-sw.js", "/media-cache-sw.js"],
        // A JShare link (/s/<slug>/…) is someone's shared file or site, served by the box. The
        // SPA fallback would answer it with this app on the owner's own installed PWA.
        // An /api download (the box certificate) must reach the box, never be answered with
        // index.html saved under the file's name.
        // The Coder desktop viewer must always come from the network, under Caddy's sandbox
        // CSP, never as this app from the fallback.
        // The Android app answers /__app/ itself (android StartPage.kt); this worker sits in front
        // of it, and its fallback would keep the phone from ever signing in again.
        navigateFallbackDenylist: [/^\/s\//, /^\/api\//, /^\/coder-vnc\.html/, /^\/__app\//],
        // The main chunk crossed Workbox's 2 MiB default (and 3 MiB on 2026-12-27); past the
        // limit it is left out of the precache, and the installed PWA would no longer open
        // offline. Code-splitting the main chunk is the lasting fix.
        maximumFileSizeToCacheInBytes: 4 * 1024 * 1024,
      },
      manifest: {
        name: "JBrain",
        short_name: "JBrain",
        description: "Personal knowledge system",
        theme_color: "#0e0f11",
        background_color: "#0e0f11",
        display: "standalone",
        icons: [
          { src: "pwa-192x192.png", sizes: "192x192", type: "image/png" },
          { src: "pwa-512x512.png", sizes: "512x512", type: "image/png" },
          {
            src: "pwa-maskable-512x512.png",
            sizes: "512x512",
            type: "image/png",
            purpose: "maskable",
          },
        ],
        // A long-press on the app's icon, not a second app: "Send to panel" straight into the
        // composer for the owner's desk panel (JPANEL_C6_PLAN.md §2 "The composer").
        shortcuts: [
          // JHealth, ready to photograph a meal (src/screens/FoodScreen.tsx).
          {
            name: "JHealth: log a meal",
            short_name: "JHealth",
            description: "Photograph a meal for JHealth",
            url: "/food/camera",
            icons: [
              { src: "food-shortcut-96.png", sizes: "96x96", type: "image/png" },
              { src: "food-shortcut-192.png", sizes: "192x192", type: "image/png" },
            ],
          },
          {
            name: "Send to panel",
            short_name: "Send to panel",
            description: "A photo, words or a question to your desk panel",
            url: "/panel/send",
            icons: [
              { src: "send-to-panel-96.png", sizes: "96x96", type: "image/png" },
              { src: "send-to-panel-192.png", sizes: "192x192", type: "image/png" },
            ],
          },
        ],
        // Share a photo (or words) from any app to the panel. The service worker keeps it and
        // opens /panel/send?shared=1, where the composer picks it up.
        share_target: {
          action: "/panel/share",
          method: "POST",
          enctype: "multipart/form-data",
          params: {
            title: "title",
            text: "text",
            url: "url",
            files: [{ name: "photo", accept: ["image/*"] }],
          },
        },
      },
    }),
  ],
  test: {
    environment: "jsdom",
    setupFiles: ["src/test/setup.ts"],
  },
});
