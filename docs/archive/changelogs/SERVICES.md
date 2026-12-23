# SERVICES — what changed when, up to 2026-12-23

> **Status:** Superseded by git history · 2026-12 — this was the running log in the header of
> `../../reference/SERVICES.md`, moved here whole and in its order (newest first). It records
> past edits: where the two disagree, that doc is right.

The `htmlrender` row renders with scripts off, two at a time, relaunches a crashed Chromium, and runs with no capabilities (canvas cold review)

Prior: The `gufo` row names Settings → LLM → Models → Catalog for a model download

Prior: The `gufo` row: an update leaves Gufo loaded when nothing it runs changed

Prior: The `rapidocr` row also detects the cameras' objects (YOLOX-nano, Apache-2.0, baked into its image by sha256, one CPU thread, `POST /detect/objects`), and `camaudio` also restreams each camera's `ch1` substream (`cam_<id>_sub`), which the api reads with ffmpeg for motion (`../../plans/LAN_CAMERAS_PLAN.md` W3f).

Prior: The `camaudio` row: go2rtc for the cameras' microphones and speakers, on its own `cameras` network with the api, its API on the host's loopback behind `camaudio.token` (`../../plans/DOOR_TALK_PLAN.md` A1).

Prior: the new Android app replaces JBrain360.

Prior: The `tts-stt` row: whisper.cpp is retired, Parakeet on :8801 is the only speech-to-text, `jbrain enable-whisper` is gone and Ops → Update deletes `whisper-models/` (`../../plans/PARAKEET_STT_PLAN.md` R1).

Prior: Every render on the render core, picture or track, from any chat or builder, waits at one gate (`image_gen/render_gate.py`) that lets a render for the warm weights go before one that would swap them out, each passed over at most twice, so parallel agents stop reloading each other's models (owner 2026-12-22).

Prior: Gufo is the only on-box LLM engine: the `local-llm` (Standard) and `flash-next` (Pooled) rows are gone, Ops → Update removes their leftovers, and there is no fallback engine (`../../plans/GUFO_ONLY_ENGINE_PLAN.md`).

Prior: attachments are backed up differentially into `backups/blobstore/` with a manifest per backup (Backups).

Prior (2026-12-21): The render core restarts `comfyui` (the supervisor's `/restart`) when its container still holds over 3 GB after a free: ComfyUI's own free keeps the weights in its RAM on this box.

Prior: SearXNG also serves `image_search` (the images category, with Google, Qwant, Openverse and Flickr images turned on).

Prior: The cloud LLM providers (Anthropic, xAI) are removed: every LLM call runs on the box's own models.

Prior: A Coder desktop session's relay serves `POST /desktop` and its gateway `POST /relay/desktop` (one desktop MCP tool for the api, run by starting `coder-desktop-mcp` for that call), for Jerv's `desktop` tool (`../../plans/JERV_DESKTOP_PLAN.md` D1).

Prior: The `stems` weights are made world-readable in the image (a URL `ADD` lands 0600 and root's, and the sidecar runs as nobody: every split failed on "Permission denied").

Prior: The `stems` sidecar: Demucs `htdemucs` on the CPU splits a song into vocals, drums, bass and other for the song page's Stems tab and `edit_music`'s `remove` (`../../plans/YUE2_MUSIC_PLAN.md` §6b), stock, on the egress-free `music` network.

Prior: `gufo-music`, YuE2's music service, is an opt-in profile that follows its weights (`../../plans/YUE2_MUSIC_PLAN.md` Y0).

Prior: `comfyui` caps its GPU queues (`GPU_MAX_HW_QUEUES=1`) so it fits beside Gufo under gfx1151's eight.

Prior: The `comfyui` image is built locally (`jbrain2-comfyui:local`): kyuz0's base pinned by digest, with its ROCm runtime rebuilt carrying Gufo's queue-residency patch, built by Ops → Update while image generation is on.

Prior: Jerv's `weather` and `news` each absorb their twins (`weather_history`, `hurricane`; `news_search`, `news_feed`), `research_report` and `external_video` take `show` (and `channel`) actions, the radio is one `radio` tool, and the plan tools are `plan` and `update_task`, TOOL_CATALOG_PLAN.md T1.

Prior: The `aidetect` sidecar (the AI-image and AI-text detectors behind `check_ai_image`, `check_ai_text` and the viewer's *Is this AI?*) is removed (owner 2026-12-16: not useful enough; a current model's short story scored 1% and an AI-edited photo 6-7%).

Prior: The `aidetect` row gains a text detector: Desklib AI Text Detector v1.01 (MIT), behind jerv's `check_ai_text`, admitted, loaded and freed the same way (a 2.3 GB ledger row, a 2.0 GB measured peak).

Prior: The `aidetect` row: open AI-image detectors (Smaug, GPTTrace v7) on the CPU, each loaded only after a free-memory check against the box's free-RAM floor, one at a time and only during a check, behind jerv's `check_ai_image` and the image viewer's *Is this AI?*.

Prior: The `render_chart` / `render_bars` charts are retired: a chart is a `canvas` page.

Prior: The Coder sandbox gets `CODER_CONTEXT` (the jcode slot's cap, through `POST /coder/session`'s `context`), which `coder-relay` overlays as the session model's `limit.context` so OpenCode compacts against the slot's real window instead of the config's 64k.

Prior: The `comfyui` row also serves FLUX.2 [klein] 9B (the Image screen's HD), as GGUF through the ComfyUI image's bundled ComfyUI-GGUF loaders; Ops → Update downloads it.

Prior: The figure tools are one: `canvas` absorbed `render_html` and `show_canvas` (`plans/FIGURE_TOOL_PLAN.md`).

Prior: The deep-research tools are gone from jerv's tool families; research is a plan filed with `save_report`, and the briefing is `news_briefing`.

Prior: ComfyUI Start falls back to the `image-provision` one-shot, whose forced recreate fixes a container left on a removed network.

Prior: The supervisor gains an `image-provision` one-shot (the Settings "Download image model": image weights synced, then `comfyui` up).

Prior: Coder attached images: the model is shown them, and the re-encode's decoder moved from the desktop image into the session image (`jbrain2-coder:local`).

Prior: The `comfyui` row: FLUX.2 [klein] 4B replaces Qwen-Image and DreamShaper, renders beside the loaded LLM, and Ops → Update syncs (and prunes) its weights.

Prior: Coder chat attachments: the gateway's `coder_core` adds `/relay/upload`, which writes a file the owner attached into the session's `~/uploads`.

Prior: Coder C6b viewer: the relay's and the gateway's `/vnc`, the api's viewer ticket and socket, and the proxy's sandbox CSP on `coder-vnc.html`, a page built with its script inlined.

Prior: Coder C6b: the supervisor's `POST /coder/reencode` decodes a desktop session's screenshot in a throwaway gVisor container and writes the PNG llama-server sees.

Prior: Coder C6a review fixes: the desktop probe runs the smoke's host check, takes its create lock and checks the memory budget; the desktop image has its own build label.

Prior: Coder C6a: the update also builds `jbrain2-coder-desktop:local` (the optional desktop) from the session image, and the supervisor runs the fixed desktop probe (`POST /coder/desktop-probe`).

Prior: Coder C3 review fixes: the update's Coder-aware unload runs inside the api (`compose exec`; the in-flight count answers loopback only), falling back to the plain unload.

Prior: Coder C3 (`../../plans/CODER_SESSIONS_PLAN.md`): the relay's ACP bridge and preview proxy, the gateway's `/relay`, `/preview` and holds, the api's Coder runner, the MCP tools through `coder-egress` (which now admits the api through its open gate), the `update/status` hold and the update's bounded wait for Coder completions.

Prior: Coder C2b (`../../plans/CODER_SESSIONS_PLAN.md`): `coder-egress` lets each gateway out only by its session's network mode (a rendered `modes.conf` inside the gate), the supervisor's `POST /coder/egress_modes`, and the gateway's `POST /egress/cut`.

Prior: the `traveller_rules` persona row (the Traveller rules companion).

Prior: Coder C2 (`../../plans/CODER_SESSIONS_PLAN.md`): the api-only `coder_secrets` volume (the relay key), the supervisor's `/coder/session*`, `/coder/budget`, `/coder/limits` and `/coder/disk/*`, the `jbrain.coder.build` label both coder images carry from `coder-runtime.sh`, and a reset that removes every Coder container, `jbc<sid>` network and disk image.

Prior: The api joins `coder_core` at runtime (`docker network connect --ip`), no longer through compose, so `docker compose run api` one-offs start again.

Prior: Coder C1 (`../../plans/CODER_SESSIONS_PLAN.md`): the `coder-egress` row, the per-session gateway `jbc-<sid>-gw`, the `coder_core`/`coder_out`/`jbc<sid>` networks, the api's `/api/coder/*` routes and Coder tasks, and the supervisor's `coder.smoke`, `coder.list` and `coder.egress_acl`.

Prior: the Coder sandbox runtime (`../../plans/CODER_SESSIONS_PLAN.md` C0): gVisor, `jbrain-coder.slice`, the `jbc+` INPUT rule and the `jbrain2-coder:local` image, installed by Ops → Update, and the supervisor's `/coder/runtime` check and `/coder/probe`.

Prior: the `flash-next` row: the container serves ONE selected model, Flash-Next or Qwen4-35B-A3B (`../../archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md`), chosen in the PWA; its llama-swap config names only that one, and its llama.cpp pin is 4066b9d.

Prior: the api's `SameSiteGuard` also admits a jlaunch live file's own top-level reload (its sandboxed page reloads cross-site), so the live 3D replay no longer drops to a refusal after a couple of minutes.

Prior: the `jlaunch` row: up to three training-repo runs go side by side (one leaves most cores idle), each pinned to its own third of the cores, one live run per job, while a built-in math job still runs alone.

Prior: the `jlaunch` row: the control server keeps each run's record on disk, so finished runs keep their result and 3D replay across a restart.

Prior: the `jlaunch` row: jobs and runs archive (and runs delete) from the Chats list's swipe menu, and a single run can be archived.

Prior: a sixth spec, `growbot_look`, trains a stand-in-place GrowBot policy, and the camera walk now takes speed and camera-height inputs.

Prior: a fifth spec, `growbot_camera_walk`, trains the second GrowBot walk from the same repo.

Prior: a spec may keep a live folder (`live_dir`) the PWA and a debug token read while it runs, and a finished result now downloads directly.

Prior: a fourth spec, `growbot_heading_walk`, trains a GrowBot walking policy from the GrowBot_Training repo on the CPU and hands back the run as the job's download.

Prior: the `growbot` row publishes UDP `8123`: SNTP for the robots, which have no internet and must set their clock before checking the box's certificate dates.

Prior: the `growbot` row: the GrowBot desk robot's creature app, `/api` shim and relay (`growbot/`), reached only through the proxy's LAN site on `:8444`, which keeps the owner's cookie from it; the `growbot_secrets` volume.

Prior: the `adguard` row: AdGuard Home as the house's DNS, host-networked on the box's LAN address, its UI/API on the docker bridge gateway only, read by the api's `/api/home-network` (`../../archive/HOME_DNS_PLAN.md`).

Prior: the `reader`, `browser` and `htmlrender` rows: all three now run the one pinned stable Chrome for Testing build (`deploy/chrome/`) instead of their base images' browsers, and `reader` and `browser` are built locally on their pinned upstream images to do it.

Prior: the `wall` row: the enrollment screen on the box's loopback `:8802`.

Prior: the `wall` row: the owner-phone enrollment screen takes its own `wall-enroll` token from the new `enroll_secrets` volume, mounted only by the api and the wall (OWNER_TUNNEL_PLAN §3.5).

Prior: the `jcode` row: revoking a share link closes its open terminals and rotates the session's preview URL (security plan S3.1). Also the `proxy` row: Caddy sets `X-Real-IP`, and the api keys its rate limits on the real client through it (security plan S3.4).

Prior: the `jcode` row: sessions run as their own unprivileged uid (no root, no `apt-get`), never see `JCODE_TOKEN`, and `/api/jcode/llm/*` is no longer publicly routed (security plan S2.1). Also the fences (security plan S2.3/S2.4): `reader` and `byparr` moved to the new egress-free `fetchers` network and `jcode` to the new egress-free `jcode_fenced`, each leaving the box only through the `egress` proxy; `local-llm`/`flash-next` no longer share a network with the sandbox; the old `jcode` network is gone.

Prior: `/internal/*` is authenticated per caller (security plan S2.2): the api mints `wall.token` and `mqtt.token` into the new `internal_secrets` volume, the `wall` and `mqtt` services mount it read-only, and `mqtt` now runs its conf and entrypoint from the checkout (`./src/deploy/mosquitto`) on a digest-pinned go-auth image.

Prior: the PWA's session cookie is `__Host-jbrain_session` on HTTPS deploys (legacy name migrated silently) and the api refuses cookie-bearing same-site / cross-site requests (security plan S1.3).

Prior: the `minecraft_dave` persona row (Minecraft_Dave, `../../plans/MINECRAFT_BEDROCK_PLAN.md` §P1).

Prior: the `browser` and `egress` rows: a fenced headless browser (playwright-mcp, pinned) on its own egress-free `browser` network, whose only way out is a Squid proxy refusing every non-public address and compose service; the `api` joins `browser` to drive it for jerv's `browse` sub-agent, and jerv gained `browse`.

Prior: backups: `deploy/backup.sh` retention is by stamp (every backup from the last 48 h, then the newest per day for 14 days, run before and after writing), stamps are UTC, a failed step leaves no final-named file, an unchanged blob tarball is skipped and each dump's `.blobs` sidecar names its tarball, which `restore.sh` uses.

Prior: the `searxng` row: general web search goes to SearXNG FIRST again, with Brave Search then Tavily as hosted backstops.

Prior: the `searxng`, `reader` and `byparr` rows: images pinned (dated tag / digest) — an update never re-pulls `latest`.

Prior: general web search now goes to Tavily first, SearXNG is its fallback.

Prior: the `sdr` row now carries the two PER-RADIO signal-path settings (tuner gain, upconverter offset).

Prior: the **`note_ingest`** persona's allowlist filled: the two note-bound graph writes, `ask_owner`, and the inherited entity reads + clock — and it now reads the knowledge base, narrowed to the note's own domain plus `general`.

Prior: added the persona (the note conversation) to the persona table. — The `gufo` row: the third on-box engine (Gufo on ROCm, built from source with our patches by `deploy/Dockerfile.gufo`), an alternative to `local-llm` like `flash-next`, never up beside another engine, with a `gufo_cache` volume for its caches (`../../plans/GUFO_ENGINE_PLAN.md` G2).

Prior: Jerv's `weather` and `news` each absorb their twins (`weather_history`, `hurricane`; `news_search`, `news_feed`), TOOL_CATALOG_PLAN.md T1.

Prior: The `aidetect` sidecar (the AI-image and AI-text detectors behind `check_ai_image`, `check_ai_text` and the viewer's *Is this AI?*) is removed (owner 2026-12-16: not useful enough; a current model's short story scored 1% and an AI-edited photo 6-7%).

Prior: The `aidetect` row gains a text detector: Desklib AI Text Detector v1.01 (MIT), behind jerv's `check_ai_text`, admitted, loaded and freed the same way (a 2.3 GB ledger row, a 2.0 GB measured peak).

Prior: The `aidetect` row: open AI-image detectors (Smaug, GPTTrace v7) on the CPU, each loaded only after a free-memory check against the box's free-RAM floor, one at a time and only during a check, behind jerv's `check_ai_image` and the image viewer's *Is this AI?*.

Prior: The `render_chart` / `render_bars` charts are retired: a chart is a `canvas` page.

Prior: The Coder sandbox gets `CODER_CONTEXT` (the jcode slot's cap, through `POST /coder/session`'s `context`), which `coder-relay` overlays as the session model's `limit.context` so OpenCode compacts against the slot's real window instead of the config's 64k.

Prior: The `comfyui` row also serves FLUX.2 [klein] 9B (the Image screen's HD), as GGUF through the ComfyUI image's bundled ComfyUI-GGUF loaders; Ops → Update downloads it.

Prior: The figure tools are one: `canvas` absorbed `render_html` and `show_canvas` (`plans/FIGURE_TOOL_PLAN.md`).

Prior: The deep-research tools are gone from jerv's tool families; research is a plan filed with `save_report`, and the briefing is `news_briefing`.

Prior: ComfyUI Start falls back to the `image-provision` one-shot, whose forced recreate fixes a container left on a removed network.

Prior: The supervisor gains an `image-provision` one-shot (the Settings "Download image model": image weights synced, then `comfyui` up).

Prior: Coder attached images: the model is shown them, and the re-encode's decoder moved from the desktop image into the session image (`jbrain2-coder:local`).

Prior: The `comfyui` row: FLUX.2 [klein] 4B replaces Qwen-Image and DreamShaper, renders beside the loaded LLM, and Ops → Update syncs (and prunes) its weights.

Prior: Coder chat attachments: the gateway's `coder_core` adds `/relay/upload`, which writes a file the owner attached into the session's `~/uploads`.

Prior: Coder C6b viewer: the relay's and the gateway's `/vnc`, the api's viewer ticket and socket, and the proxy's sandbox CSP on `coder-vnc.html`, a page built with its script inlined.

Prior: Coder C6b: the supervisor's `POST /coder/reencode` decodes a desktop session's screenshot in a throwaway gVisor container and writes the PNG llama-server sees.

Prior: Coder C6a review fixes: the desktop probe runs the smoke's host check, takes its create lock and checks the memory budget; the desktop image has its own build label.

Prior: Coder C6a: the update also builds `jbrain2-coder-desktop:local` (the optional desktop) from the session image, and the supervisor runs the fixed desktop probe (`POST /coder/desktop-probe`).

Prior: Coder C3 review fixes: the update's Coder-aware unload runs inside the api (`compose exec`; the in-flight count answers loopback only), falling back to the plain unload.

Prior: Coder C3 (`../../plans/CODER_SESSIONS_PLAN.md`): the relay's ACP bridge and preview proxy, the gateway's `/relay`, `/preview` and holds, the api's Coder runner, the MCP tools through `coder-egress` (which now admits the api through its open gate), the `update/status` hold and the update's bounded wait for Coder completions.

Prior: Coder C2b (`../../plans/CODER_SESSIONS_PLAN.md`): `coder-egress` lets each gateway out only by its session's network mode (a rendered `modes.conf` inside the gate), the supervisor's `POST /coder/egress_modes`, and the gateway's `POST /egress/cut`.

Prior: the `traveller_rules` persona row (the Traveller rules companion).

Prior: Coder C2 (`../../plans/CODER_SESSIONS_PLAN.md`): the api-only `coder_secrets` volume (the relay key), the supervisor's `/coder/session*`, `/coder/budget`, `/coder/limits` and `/coder/disk/*`, the `jbrain.coder.build` label both coder images carry from `coder-runtime.sh`, and a reset that removes every Coder container, `jbc<sid>` network and disk image.

Prior: The api joins `coder_core` at runtime (`docker network connect --ip`), no longer through compose, so `docker compose run api` one-offs start again.

Prior: Coder C1 (`../../plans/CODER_SESSIONS_PLAN.md`): the `coder-egress` row, the per-session gateway `jbc-<sid>-gw`, the `coder_core`/`coder_out`/`jbc<sid>` networks, the api's `/api/coder/*` routes and Coder tasks, and the supervisor's `coder.smoke`, `coder.list` and `coder.egress_acl`.

Prior: the Coder sandbox runtime (`../../plans/CODER_SESSIONS_PLAN.md` C0): gVisor, `jbrain-coder.slice`, the `jbc+` INPUT rule and the `jbrain2-coder:local` image, installed by Ops → Update, and the supervisor's `/coder/runtime` check and `/coder/probe`.

Prior: the `flash-next` row: the container serves ONE selected model, Flash-Next or Qwen4-35B-A3B (`../../archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md`), chosen in the PWA; its llama-swap config names only that one, and its llama.cpp pin is 4066b9d.

Prior: the api's `SameSiteGuard` also admits a jlaunch live file's own top-level reload (its sandboxed page reloads cross-site), so the live 3D replay no longer drops to a refusal after a couple of minutes.

Prior: the `jlaunch` row: up to three training-repo runs go side by side (one leaves most cores idle), each pinned to its own third of the cores, one live run per job, while a built-in math job still runs alone.

Prior: the `jlaunch` row: the control server keeps each run's record on disk, so finished runs keep their result and 3D replay across a restart.

Prior: the `jlaunch` row: jobs and runs archive (and runs delete) from the Chats list's swipe menu, and a single run can be archived.

Prior: a sixth spec, `growbot_look`, trains a stand-in-place GrowBot policy, and the camera walk now takes speed and camera-height inputs.

Prior: a fifth spec, `growbot_camera_walk`, trains the second GrowBot walk from the same repo.

Prior: a spec may keep a live folder (`live_dir`) the PWA and a debug token read while it runs, and a finished result now downloads directly.

Prior: a fourth spec, `growbot_heading_walk`, trains a GrowBot walking policy from the GrowBot_Training repo on the CPU and hands back the run as the job's download.

Prior: the `growbot` row publishes UDP `8123`: SNTP for the robots, which have no internet and must set their clock before checking the box's certificate dates.

Prior: the `growbot` row: the GrowBot desk robot's creature app, `/api` shim and relay (`growbot/`), reached only through the proxy's LAN site on `:8444`, which keeps the owner's cookie from it; the `growbot_secrets` volume.

Prior: the `adguard` row: AdGuard Home as the house's DNS, host-networked on the box's LAN address, its UI/API on the docker bridge gateway only, read by the api's `/api/home-network` (`../../archive/HOME_DNS_PLAN.md`).

Prior: the `reader`, `browser` and `htmlrender` rows: all three now run the one pinned stable Chrome for Testing build (`deploy/chrome/`) instead of their base images' browsers, and `reader` and `browser` are built locally on their pinned upstream images to do it.

Prior: the `wall` row: the enrollment screen on the box's loopback `:8802`.

Prior: the `wall` row: the owner-phone enrollment screen takes its own `wall-enroll` token from the new `enroll_secrets` volume, mounted only by the api and the wall (OWNER_TUNNEL_PLAN §3.5).

Prior: the `jcode` row: revoking a share link closes its open terminals and rotates the session's preview URL (security plan S3.1). Also the `proxy` row: Caddy sets `X-Real-IP`, and the api keys its rate limits on the real client through it (security plan S3.4).

Prior: the `jcode` row: sessions run as their own unprivileged uid (no root, no `apt-get`), never see `JCODE_TOKEN`, and `/api/jcode/llm/*` is no longer publicly routed (security plan S2.1). Also the fences (security plan S2.3/S2.4): `reader` and `byparr` moved to the new egress-free `fetchers` network and `jcode` to the new egress-free `jcode_fenced`, each leaving the box only through the `egress` proxy; `local-llm`/`flash-next` no longer share a network with the sandbox; the old `jcode` network is gone.

Prior: `/internal/*` is authenticated per caller (security plan S2.2): the api mints `wall.token` and `mqtt.token` into the new `internal_secrets` volume, the `wall` and `mqtt` services mount it read-only, and `mqtt` now runs its conf and entrypoint from the checkout (`./src/deploy/mosquitto`) on a digest-pinned go-auth image.

Prior: the PWA's session cookie is `__Host-jbrain_session` on HTTPS deploys (legacy name migrated silently) and the api refuses cookie-bearing same-site / cross-site requests (security plan S1.3).

Prior: the `minecraft_dave` persona row (Minecraft_Dave, `../../plans/MINECRAFT_BEDROCK_PLAN.md` §P1).

Prior: the `browser` and `egress` rows: a fenced headless browser (playwright-mcp, pinned) on its own egress-free `browser` network, whose only way out is a Squid proxy refusing every non-public address and compose service; the `api` joins `browser` to drive it for jerv's `browse` sub-agent, and jerv gained `browse`.

Prior: backups: `deploy/backup.sh` retention is by stamp (every backup from the last 48 h, then the newest per day for 14 days, run before and after writing), stamps are UTC, a failed step leaves no final-named file, an unchanged blob tarball is skipped and each dump's `.blobs` sidecar names its tarball, which `restore.sh` uses.

Prior: the `searxng` row: general web search goes to SearXNG FIRST again, with Brave Search then Tavily as hosted backstops.

Prior: the `searxng`, `reader` and `byparr` rows: images pinned (dated tag / digest) — an update never re-pulls `latest`.

Prior: general web search now goes to Tavily first, SearXNG is its fallback.

Prior: the `sdr` row now carries the two PER-RADIO signal-path settings (tuner gain, upconverter offset).

Prior: the **`note_ingest`** persona's allowlist filled: the two note-bound graph writes, `ask_owner`, and the inherited entity reads + clock — and it now reads the knowledge base, narrowed to the note's own domain plus `general`.

Prior: added the persona (the note conversation) to the persona table.
