# JBrain2 — Services & components map

> **Status:** Living · **Last verified:** 2026-12-23 — The `gufo` row: an update leaves Gufo loaded when nothing it runs changed. Prior: The `rapidocr` row also detects the cameras' objects (YOLOX-nano, Apache-2.0, baked into its image by sha256, one CPU thread, `POST /detect/objects`), and `camaudio` also restreams each camera's `ch1` substream (`cam_<id>_sub`), which the api reads with ffmpeg for motion (`../plans/LAN_CAMERAS_PLAN.md` W3f). Prior: The `camaudio` row: go2rtc for the cameras' microphones and speakers, on its own `cameras` network with the api, its API on the host's loopback behind `camaudio.token` (`../plans/DOOR_TALK_PLAN.md` A1). Prior: the new Android app replaces JBrain360. Prior: The `tts-stt` row: whisper.cpp is retired, Parakeet on :8801 is the only speech-to-text, `jbrain enable-whisper` is gone and Ops → Update deletes `whisper-models/` (`../plans/PARAKEET_STT_PLAN.md` R1). Prior: Every render on the render core, picture or track, from any chat or builder, waits at one gate (`image_gen/render_gate.py`) that lets a render for the warm weights go before one that would swap them out, each passed over at most twice, so parallel agents stop reloading each other's models (owner 2026-12-22). Prior: Gufo is the only on-box LLM engine: the `local-llm` (Standard) and `flash-next` (Pooled) rows are gone, Ops → Update removes their leftovers, and there is no fallback engine (`../plans/GUFO_ONLY_ENGINE_PLAN.md`). Prior: attachments are backed up differentially into `backups/blobstore/` with a manifest per backup (Backups). Prior (2026-12-21): The render core restarts `comfyui` (the supervisor's `/restart`) when its container still holds over 3 GB after a free: ComfyUI's own free keeps the weights in its RAM on this box. Prior: SearXNG also serves `image_search` (the images category, with Google, Qwant, Openverse and Flickr images turned on). Prior: The cloud LLM providers (Anthropic, xAI) are removed: every LLM call runs on the box's own models. Prior: A Coder desktop session's relay serves `POST /desktop` and its gateway `POST /relay/desktop` (one desktop MCP tool for the api, run by starting `coder-desktop-mcp` for that call), for Jerv's `desktop` tool (`../plans/JERV_DESKTOP_PLAN.md` D1). Prior: The `stems` weights are made world-readable in the image (a URL `ADD` lands 0600 and root's, and the sidecar runs as nobody: every split failed on "Permission denied"). Prior: The `stems` sidecar: Demucs `htdemucs` on the CPU splits a song into vocals, drums, bass and other for the song page's Stems tab and `edit_music`'s `remove` (`../plans/YUE2_MUSIC_PLAN.md` §6b), stock, on the egress-free `music` network. Prior: `gufo-music`, YuE2's music service, is an opt-in profile that follows its weights (`../plans/YUE2_MUSIC_PLAN.md` Y0). Prior: `comfyui` caps its GPU queues (`GPU_MAX_HW_QUEUES=1`) so it fits beside Gufo under gfx1151's eight. Prior: The `comfyui` image is built locally (`jbrain2-comfyui:local`): kyuz0's base pinned by digest, with its ROCm runtime rebuilt carrying Gufo's queue-residency patch, built by Ops → Update while image generation is on. Prior: Jerv's `weather` and `news` each absorb their twins (`weather_history`, `hurricane`; `news_search`, `news_feed`), `research_report` and `external_video` take `show` (and `channel`) actions, the radio is one `radio` tool, and the plan tools are `plan` and `update_task`, TOOL_CATALOG_PLAN.md T1. Prior: The `aidetect` sidecar (the AI-image and AI-text detectors behind `check_ai_image`, `check_ai_text` and the viewer's *Is this AI?*) is removed (owner 2026-12-16: not useful enough; a current model's short story scored 1% and an AI-edited photo 6-7%). Prior: The `aidetect` row gains a text detector: Desklib AI Text Detector v1.01 (MIT), behind jerv's `check_ai_text`, admitted, loaded and freed the same way (a 2.3 GB ledger row, a 2.0 GB measured peak). Prior: The `aidetect` row: open AI-image detectors (Smaug, GPTTrace v7) on the CPU, each loaded only after a free-memory check against the box's free-RAM floor, one at a time and only during a check, behind jerv's `check_ai_image` and the image viewer's *Is this AI?*. Prior: The `render_chart` / `render_bars` charts are retired: a chart is a `canvas` page. Prior: The Coder sandbox gets `CODER_CONTEXT` (the jcode slot's cap, through `POST /coder/session`'s `context`), which `coder-relay` overlays as the session model's `limit.context` so OpenCode compacts against the slot's real window instead of the config's 64k. Prior: The `comfyui` row also serves FLUX.2 [klein] 9B (the Image screen's HD), as GGUF through the ComfyUI image's bundled ComfyUI-GGUF loaders; Ops → Update downloads it. Prior: The figure tools are one: `canvas` absorbed `render_html` and `show_canvas` (`plans/FIGURE_TOOL_PLAN.md`). Prior: The deep-research tools are gone from jerv's tool families; research is a plan filed with `save_report`, and the briefing is `news_briefing`. Prior: ComfyUI Start falls back to the `image-provision` one-shot, whose forced recreate fixes a container left on a removed network. Prior: The supervisor gains an `image-provision` one-shot (the Settings "Download image model": image weights synced, then `comfyui` up). Prior: Coder attached images: the model is shown them, and the re-encode's decoder moved from the desktop image into the session image (`jbrain2-coder:local`). Prior: The `comfyui` row: FLUX.2 [klein] 4B replaces Qwen-Image and DreamShaper, renders beside the loaded LLM, and Ops → Update syncs (and prunes) its weights. Prior: Coder chat attachments: the gateway's `coder_core` adds `/relay/upload`, which writes a file the owner attached into the session's `~/uploads`. Prior: Coder C6b viewer: the relay's and the gateway's `/vnc`, the api's viewer ticket and socket, and the proxy's sandbox CSP on `coder-vnc.html`, a page built with its script inlined. Prior: Coder C6b: the supervisor's `POST /coder/reencode` decodes a desktop session's screenshot in a throwaway gVisor container and writes the PNG llama-server sees. Prior: Coder C6a review fixes: the desktop probe runs the smoke's host check, takes its create lock and checks the memory budget; the desktop image has its own build label. Prior: Coder C6a: the update also builds `jbrain2-coder-desktop:local` (the optional desktop) from the session image, and the supervisor runs the fixed desktop probe (`POST /coder/desktop-probe`). Prior: Coder C3 review fixes: the update's Coder-aware unload runs inside the api (`compose exec`; the in-flight count answers loopback only), falling back to the plain unload. Prior: Coder C3 (`../plans/CODER_SESSIONS_PLAN.md`): the relay's ACP bridge and preview proxy, the gateway's `/relay`, `/preview` and holds, the api's Coder runner, the MCP tools through `coder-egress` (which now admits the api through its open gate), the `update/status` hold and the update's bounded wait for Coder completions. Prior: Coder C2b (`../plans/CODER_SESSIONS_PLAN.md`): `coder-egress` lets each gateway out only by its session's network mode (a rendered `modes.conf` inside the gate), the supervisor's `POST /coder/egress_modes`, and the gateway's `POST /egress/cut`. Prior: the `traveller_rules` persona row (the Traveller rules companion). Prior: Coder C2 (`../plans/CODER_SESSIONS_PLAN.md`): the api-only `coder_secrets` volume (the relay key), the supervisor's `/coder/session*`, `/coder/budget`, `/coder/limits` and `/coder/disk/*`, the `jbrain.coder.build` label both coder images carry from `coder-runtime.sh`, and a reset that removes every Coder container, `jbc<sid>` network and disk image. Prior: The api joins `coder_core` at runtime (`docker network connect --ip`), no longer through compose, so `docker compose run api` one-offs start again. Prior: Coder C1 (`../plans/CODER_SESSIONS_PLAN.md`): the `coder-egress` row, the per-session gateway `jbc-<sid>-gw`, the `coder_core`/`coder_out`/`jbc<sid>` networks, the api's `/api/coder/*` routes and Coder tasks, and the supervisor's `coder.smoke`, `coder.list` and `coder.egress_acl`. Prior: the Coder sandbox runtime (`../plans/CODER_SESSIONS_PLAN.md` C0): gVisor, `jbrain-coder.slice`, the `jbc+` INPUT rule and the `jbrain2-coder:local` image, installed by Ops → Update, and the supervisor's `/coder/runtime` check and `/coder/probe`. Prior: the `flash-next` row: the container serves ONE selected model, Flash-Next or Qwen4-35B-A3B (`../archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md`), chosen in the PWA; its llama-swap config names only that one, and its llama.cpp pin is 4066b9d. Prior: the api's `SameSiteGuard` also admits a jlaunch live file's own top-level reload (its sandboxed page reloads cross-site), so the live 3D replay no longer drops to a refusal after a couple of minutes. Prior: the `jlaunch` row: up to three training-repo runs go side by side (one leaves most cores idle), each pinned to its own third of the cores, one live run per job, while a built-in math job still runs alone. Prior: the `jlaunch` row: the control server keeps each run's record on disk, so finished runs keep their result and 3D replay across a restart. Prior: the `jlaunch` row: jobs and runs archive (and runs delete) from the Chats list's swipe menu, and a single run can be archived. Prior: a sixth spec, `growbot_look`, trains a stand-in-place GrowBot policy, and the camera walk now takes speed and camera-height inputs. Prior: a fifth spec, `growbot_camera_walk`, trains the second GrowBot walk from the same repo. Prior: a spec may keep a live folder (`live_dir`) the PWA and a debug token read while it runs, and a finished result now downloads directly. Prior: a fourth spec, `growbot_heading_walk`, trains a GrowBot walking policy from the GrowBot_Training repo on the CPU and hands back the run as the job's download. Prior: the `growbot` row publishes UDP `8123`: SNTP for the robots, which have no internet and must set their clock before checking the box's certificate dates. Prior: the `growbot` row: the GrowBot desk robot's creature app, `/api` shim and relay (`growbot/`), reached only through the proxy's LAN site on `:8444`, which keeps the owner's cookie from it; the `growbot_secrets` volume. Prior: the `adguard` row: AdGuard Home as the house's DNS, host-networked on the box's LAN address, its UI/API on the docker bridge gateway only, read by the api's `/api/home-network` (`../archive/HOME_DNS_PLAN.md`). Prior: the `reader`, `browser` and `htmlrender` rows: all three now run the one pinned stable Chrome for Testing build (`deploy/chrome/`) instead of their base images' browsers, and `reader` and `browser` are built locally on their pinned upstream images to do it. Prior: the `wall` row: the enrollment screen on the box's loopback `:8802`. Prior: the `wall` row: the owner-phone enrollment screen takes its own `wall-enroll` token from the new `enroll_secrets` volume, mounted only by the api and the wall (OWNER_TUNNEL_PLAN §3.5). Prior: the `jcode` row: revoking a share link closes its open terminals and rotates the session's preview URL (security plan S3.1). Also the `proxy` row: Caddy sets `X-Real-IP`, and the api keys its rate limits on the real client through it (security plan S3.4). Prior: the `jcode` row: sessions run as their own unprivileged uid (no root, no `apt-get`), never see `JCODE_TOKEN`, and `/api/jcode/llm/*` is no longer publicly routed (security plan S2.1). Also the fences (security plan S2.3/S2.4): `reader` and `byparr` moved to the new egress-free `fetchers` network and `jcode` to the new egress-free `jcode_fenced`, each leaving the box only through the `egress` proxy; `local-llm`/`flash-next` no longer share a network with the sandbox; the old `jcode` network is gone. Prior: `/internal/*` is authenticated per caller (security plan S2.2): the api mints `wall.token` and `mqtt.token` into the new `internal_secrets` volume, the `wall` and `mqtt` services mount it read-only, and `mqtt` now runs its conf and entrypoint from the checkout (`./src/deploy/mosquitto`) on a digest-pinned go-auth image. Prior: the PWA's session cookie is `__Host-jbrain_session` on HTTPS deploys (legacy name migrated silently) and the api refuses cookie-bearing same-site / cross-site requests (security plan S1.3). Prior: the `minecraft_dave` persona row (Minecraft_Dave, `../plans/MINECRAFT_BEDROCK_PLAN.md` §P1). Prior: the `browser` and `egress` rows: a fenced headless browser (playwright-mcp, pinned) on its own egress-free `browser` network, whose only way out is a Squid proxy refusing every non-public address and compose service; the `api` joins `browser` to drive it for jerv's `browse` sub-agent, and jerv gained `browse`. Prior: backups: `deploy/backup.sh` retention is by stamp (every backup from the last 48 h, then the newest per day for 14 days, run before and after writing), stamps are UTC, a failed step leaves no final-named file, an unchanged blob tarball is skipped and each dump's `.blobs` sidecar names its tarball, which `restore.sh` uses. Prior: the `searxng` row: general web search goes to SearXNG FIRST again, with Brave Search then Tavily as hosted backstops. Prior: the `searxng`, `reader` and `byparr` rows: images pinned (dated tag / digest) — an update never re-pulls `latest`. Prior: general web search now goes to Tavily first, SearXNG is its fallback. Prior: the `sdr` row now carries the two PER-RADIO signal-path settings (tuner gain, upconverter offset). Prior: the **`note_ingest`** persona's allowlist filled: the two note-bound graph writes, `ask_owner`, and the inherited entity reads + clock — and it now reads the knowledge base, narrowed to the note's own domain plus `general`. Prior: added the persona (the note conversation) to the persona table. — The `gufo` row: the third on-box engine (Gufo on ROCm, built from source with our patches by `deploy/Dockerfile.gufo`), an alternative to `local-llm` like `flash-next`, never up beside another engine, with a `gufo_cache` volume for its caches (`../plans/GUFO_ENGINE_PLAN.md` G2). Prior: Jerv's `weather` and `news` each absorb their twins (`weather_history`, `hurricane`; `news_search`, `news_feed`), TOOL_CATALOG_PLAN.md T1. Prior: The `aidetect` sidecar (the AI-image and AI-text detectors behind `check_ai_image`, `check_ai_text` and the viewer's *Is this AI?*) is removed (owner 2026-12-16: not useful enough; a current model's short story scored 1% and an AI-edited photo 6-7%). Prior: The `aidetect` row gains a text detector: Desklib AI Text Detector v1.01 (MIT), behind jerv's `check_ai_text`, admitted, loaded and freed the same way (a 2.3 GB ledger row, a 2.0 GB measured peak). Prior: The `aidetect` row: open AI-image detectors (Smaug, GPTTrace v7) on the CPU, each loaded only after a free-memory check against the box's free-RAM floor, one at a time and only during a check, behind jerv's `check_ai_image` and the image viewer's *Is this AI?*. Prior: The `render_chart` / `render_bars` charts are retired: a chart is a `canvas` page. Prior: The Coder sandbox gets `CODER_CONTEXT` (the jcode slot's cap, through `POST /coder/session`'s `context`), which `coder-relay` overlays as the session model's `limit.context` so OpenCode compacts against the slot's real window instead of the config's 64k. Prior: The `comfyui` row also serves FLUX.2 [klein] 9B (the Image screen's HD), as GGUF through the ComfyUI image's bundled ComfyUI-GGUF loaders; Ops → Update downloads it. Prior: The figure tools are one: `canvas` absorbed `render_html` and `show_canvas` (`plans/FIGURE_TOOL_PLAN.md`). Prior: The deep-research tools are gone from jerv's tool families; research is a plan filed with `save_report`, and the briefing is `news_briefing`. Prior: ComfyUI Start falls back to the `image-provision` one-shot, whose forced recreate fixes a container left on a removed network. Prior: The supervisor gains an `image-provision` one-shot (the Settings "Download image model": image weights synced, then `comfyui` up). Prior: Coder attached images: the model is shown them, and the re-encode's decoder moved from the desktop image into the session image (`jbrain2-coder:local`). Prior: The `comfyui` row: FLUX.2 [klein] 4B replaces Qwen-Image and DreamShaper, renders beside the loaded LLM, and Ops → Update syncs (and prunes) its weights. Prior: Coder chat attachments: the gateway's `coder_core` adds `/relay/upload`, which writes a file the owner attached into the session's `~/uploads`. Prior: Coder C6b viewer: the relay's and the gateway's `/vnc`, the api's viewer ticket and socket, and the proxy's sandbox CSP on `coder-vnc.html`, a page built with its script inlined. Prior: Coder C6b: the supervisor's `POST /coder/reencode` decodes a desktop session's screenshot in a throwaway gVisor container and writes the PNG llama-server sees. Prior: Coder C6a review fixes: the desktop probe runs the smoke's host check, takes its create lock and checks the memory budget; the desktop image has its own build label. Prior: Coder C6a: the update also builds `jbrain2-coder-desktop:local` (the optional desktop) from the session image, and the supervisor runs the fixed desktop probe (`POST /coder/desktop-probe`). Prior: Coder C3 review fixes: the update's Coder-aware unload runs inside the api (`compose exec`; the in-flight count answers loopback only), falling back to the plain unload. Prior: Coder C3 (`../plans/CODER_SESSIONS_PLAN.md`): the relay's ACP bridge and preview proxy, the gateway's `/relay`, `/preview` and holds, the api's Coder runner, the MCP tools through `coder-egress` (which now admits the api through its open gate), the `update/status` hold and the update's bounded wait for Coder completions. Prior: Coder C2b (`../plans/CODER_SESSIONS_PLAN.md`): `coder-egress` lets each gateway out only by its session's network mode (a rendered `modes.conf` inside the gate), the supervisor's `POST /coder/egress_modes`, and the gateway's `POST /egress/cut`. Prior: the `traveller_rules` persona row (the Traveller rules companion). Prior: Coder C2 (`../plans/CODER_SESSIONS_PLAN.md`): the api-only `coder_secrets` volume (the relay key), the supervisor's `/coder/session*`, `/coder/budget`, `/coder/limits` and `/coder/disk/*`, the `jbrain.coder.build` label both coder images carry from `coder-runtime.sh`, and a reset that removes every Coder container, `jbc<sid>` network and disk image. Prior: The api joins `coder_core` at runtime (`docker network connect --ip`), no longer through compose, so `docker compose run api` one-offs start again. Prior: Coder C1 (`../plans/CODER_SESSIONS_PLAN.md`): the `coder-egress` row, the per-session gateway `jbc-<sid>-gw`, the `coder_core`/`coder_out`/`jbc<sid>` networks, the api's `/api/coder/*` routes and Coder tasks, and the supervisor's `coder.smoke`, `coder.list` and `coder.egress_acl`. Prior: the Coder sandbox runtime (`../plans/CODER_SESSIONS_PLAN.md` C0): gVisor, `jbrain-coder.slice`, the `jbc+` INPUT rule and the `jbrain2-coder:local` image, installed by Ops → Update, and the supervisor's `/coder/runtime` check and `/coder/probe`. Prior: the `flash-next` row: the container serves ONE selected model, Flash-Next or Qwen4-35B-A3B (`../archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md`), chosen in the PWA; its llama-swap config names only that one, and its llama.cpp pin is 4066b9d. Prior: the api's `SameSiteGuard` also admits a jlaunch live file's own top-level reload (its sandboxed page reloads cross-site), so the live 3D replay no longer drops to a refusal after a couple of minutes. Prior: the `jlaunch` row: up to three training-repo runs go side by side (one leaves most cores idle), each pinned to its own third of the cores, one live run per job, while a built-in math job still runs alone. Prior: the `jlaunch` row: the control server keeps each run's record on disk, so finished runs keep their result and 3D replay across a restart. Prior: the `jlaunch` row: jobs and runs archive (and runs delete) from the Chats list's swipe menu, and a single run can be archived. Prior: a sixth spec, `growbot_look`, trains a stand-in-place GrowBot policy, and the camera walk now takes speed and camera-height inputs. Prior: a fifth spec, `growbot_camera_walk`, trains the second GrowBot walk from the same repo. Prior: a spec may keep a live folder (`live_dir`) the PWA and a debug token read while it runs, and a finished result now downloads directly. Prior: a fourth spec, `growbot_heading_walk`, trains a GrowBot walking policy from the GrowBot_Training repo on the CPU and hands back the run as the job's download. Prior: the `growbot` row publishes UDP `8123`: SNTP for the robots, which have no internet and must set their clock before checking the box's certificate dates. Prior: the `growbot` row: the GrowBot desk robot's creature app, `/api` shim and relay (`growbot/`), reached only through the proxy's LAN site on `:8444`, which keeps the owner's cookie from it; the `growbot_secrets` volume. Prior: the `adguard` row: AdGuard Home as the house's DNS, host-networked on the box's LAN address, its UI/API on the docker bridge gateway only, read by the api's `/api/home-network` (`../archive/HOME_DNS_PLAN.md`). Prior: the `reader`, `browser` and `htmlrender` rows: all three now run the one pinned stable Chrome for Testing build (`deploy/chrome/`) instead of their base images' browsers, and `reader` and `browser` are built locally on their pinned upstream images to do it. Prior: the `wall` row: the enrollment screen on the box's loopback `:8802`. Prior: the `wall` row: the owner-phone enrollment screen takes its own `wall-enroll` token from the new `enroll_secrets` volume, mounted only by the api and the wall (OWNER_TUNNEL_PLAN §3.5). Prior: the `jcode` row: revoking a share link closes its open terminals and rotates the session's preview URL (security plan S3.1). Also the `proxy` row: Caddy sets `X-Real-IP`, and the api keys its rate limits on the real client through it (security plan S3.4). Prior: the `jcode` row: sessions run as their own unprivileged uid (no root, no `apt-get`), never see `JCODE_TOKEN`, and `/api/jcode/llm/*` is no longer publicly routed (security plan S2.1). Also the fences (security plan S2.3/S2.4): `reader` and `byparr` moved to the new egress-free `fetchers` network and `jcode` to the new egress-free `jcode_fenced`, each leaving the box only through the `egress` proxy; `local-llm`/`flash-next` no longer share a network with the sandbox; the old `jcode` network is gone. Prior: `/internal/*` is authenticated per caller (security plan S2.2): the api mints `wall.token` and `mqtt.token` into the new `internal_secrets` volume, the `wall` and `mqtt` services mount it read-only, and `mqtt` now runs its conf and entrypoint from the checkout (`./src/deploy/mosquitto`) on a digest-pinned go-auth image. Prior: the PWA's session cookie is `__Host-jbrain_session` on HTTPS deploys (legacy name migrated silently) and the api refuses cookie-bearing same-site / cross-site requests (security plan S1.3). Prior: the `minecraft_dave` persona row (Minecraft_Dave, `../plans/MINECRAFT_BEDROCK_PLAN.md` §P1). Prior: the `browser` and `egress` rows: a fenced headless browser (playwright-mcp, pinned) on its own egress-free `browser` network, whose only way out is a Squid proxy refusing every non-public address and compose service; the `api` joins `browser` to drive it for jerv's `browse` sub-agent, and jerv gained `browse`. Prior: backups: `deploy/backup.sh` retention is by stamp (every backup from the last 48 h, then the newest per day for 14 days, run before and after writing), stamps are UTC, a failed step leaves no final-named file, an unchanged blob tarball is skipped and each dump's `.blobs` sidecar names its tarball, which `restore.sh` uses. Prior: the `searxng` row: general web search goes to SearXNG FIRST again, with Brave Search then Tavily as hosted backstops. Prior: the `searxng`, `reader` and `byparr` rows: images pinned (dated tag / digest) — an update never re-pulls `latest`. Prior: general web search now goes to Tavily first, SearXNG is its fallback. Prior: the `sdr` row now carries the two PER-RADIO signal-path settings (tuner gain, upconverter offset). Prior: the **`note_ingest`** persona's allowlist filled: the two note-bound graph writes, `ask_owner`, and the inherited entity reads + clock — and it now reads the knowledge base, narrowed to the note's own domain plus `general`. Prior: added the persona (the note conversation) to the persona table.

The concrete inventory of everything the box runs and everything baked into it:
the Docker containers, the two apps (the PWA and the Android app),
the on-box GPU model services, and the functions that ride on top (the agent,
the knowledge pipeline, the workflow engine, the wiki). Where `ARCHITECTURE.md`
explains the *design* and the *why*, this is the *what's actually here*.

Everything is one Docker Compose stack (`deploy/docker-compose.yml`, project name
`jbrain`) on one Ubuntu host. Most services are internal-only; only `proxy`
(80/443, the LAN-only GrowBot site on :8444, and the owner site on :8443, which only a paired phone's certificate opens), the `wall` display (LAN :8800) and `growbot`'s
robot clock (SNTP, LAN UDP :8123) publish a port.

## The stack at a glance

**Core — always on (no profile):**

| Service | Tech | Role | Net |
|---|---|---|---|
| `proxy` | Caddy | TLS termination (Let's Encrypt direct, or plain HTTP behind the tunnel), serves the built PWA, routes `/api`, LAN HTTPS for `jbrain.local`, the GrowBot site `jbrain.local:8444` (to `growbot`, the Cookie header rebuilt to `gb_session` alone, `/internal*` refused), jcode-preview wildcard. Ports 80/443 and 8444; the owner site's 8443 is published for paired phones. Overwrites `X-Real-IP` with its own peer on every request to the api, which is what the api's per-client rate limits and panel nudges read (`backend/src/jbrain/api/client_ip.py`): believed only from this container, and `Cf-Connecting-IP` only when that peer is `cloudflared`. | edge |
| `api` | FastAPI (async) | The REST API, auth, CRUD, search, agent chat. The internet-facing surface — never mounts the Docker socket. Serves `/api/coder/llm/v1/*` and `/api/coder/mcp` to the Coder gateways alone (a `coder_core` peer check; Caddy 404s both from outside), and runs the 60 s Coder public-address task (through `coder-egress`) and the 10-minute Coder ledger sweep. | edge, internal, jcode, jlaunch, render, radio, sandbox, panel, browser, growbot_lane; coder_core (10.230.0.3) attached at runtime, not in compose (a fixed address there breaks every `compose run api` one-off): coder-runtime.sh each update, the supervisor on each egress push and smoke start |
| `worker` | same image as `api` | Postgres job-queue consumer: extraction, chunking, embedding, analysis, wiki builds, the scheduled sweeps. | internal |
| `db` | TimescaleDB-HA (Postgres 17 + Timescale + PostGIS + pgvector) | The single stateful service — relational + vector + FTS + time-series + geo + job queue + workflow state. | internal |
| `embed` | HF text-embeddings-inference (CPU) | Local embeddings (`bge-small-en-v1.5`, 384-dim, 1 GB cap). Model = env var; swap ⇒ re-embed job. | internal |
| `supervisor` | minimal socket-mounted service | Holds the Docker socket; a fixed command set (status/restart/start/stop/logs/update/rebuild/provision/image-provision/export/import/reset, plus `/metrics` and `/usb` host reads, and the Coder commands: the `/coder/runtime` check, the `/coder/probe` and `/coder/smoke` one-shots, `/coder/list` and `/coder/egress_acl`; see *Coder C1* below) behind an internal token. Drives the Ops screen. | internal |
| `searxng` | SearXNG | Self-hosted metasearch backing `jerv`'s `web_search` (general, + infoboxes/instant answers — asked FIRST; a thin, degraded or failed answer falls through to Brave Search, then Tavily, see `ASSISTANT.md`), `news` with a `query` (news category, dated leads), `science_search` (science category, paper leads), and `image_search` (images category, direct photo addresses from many sites). Reached only by the KB-blind `jerv` and the jcode search bridge (the sandbox has no route here — the api brokers). Image pinned to a dated build in `docker-compose.yml`; bump the tag to upgrade. | internal |
| `reader` | headless-Chromium reader (r.jina.ai-compatible) | `web_fetch` fallback renderer for bot-walled / JS-only pages. Built locally (`deploy/Dockerfile.reader`) on the digest-pinned upstream image, with its 2024 Chrome replaced by the pinned stable Chrome (see *Pinned Chrome* below). **Fenced:** only on `fetchers` (`internal: true`); its Chromium is pointed at `egress` (proxy env plus the api's per-request `X-Proxy-Url`), its one way off the box. Whether this image's Chromium honors them is an on-box check (`POST /api/debug/fetch` with `tier=reader`). | fetchers |
| `byparr` | Byparr (stealth headless browser, FlareSolverr-compatible) | `web_fetch`'s challenge-solver leg (direct → reader → byparr → Tavily): solves bot-wall challenges and returns the solved HTML; a genuine miss falls through to Tavily. See `../plans/CHALLENGE_SOLVER_PLAN.md`. Image pinned by digest. **Fenced** like `reader`: only on `fetchers`; `PROXY_SERVER` in its env and the api's `X-Proxy-Server` header on every solve name `egress` as its proxy. | fetchers |
| `browser` | Microsoft playwright-mcp (headless Chromium, MCP over streamable HTTP) | The browser jerv's `browse` sub-agent drives — the api runs the loop through the LLM adapter and calls this at `http://browser:8931/mcp`; it has no model of its own. `--isolated` in-memory profile, `read_only` root with size-capped tmpfs scratch, no env/port (one read-only mount: its launch config). **Fenced by the network:** only on `browser` (`internal: true`), so its one way off the box is the `egress` proxy. Built locally (`deploy/Dockerfile.browser`) on the tag + digest pinned upstream image, launching the pinned stable Chrome (`--executable-path`) instead of the dev-build Chromium upstream bundles. See `../plans/BROWSER_AGENT_PLAN.md`. | browser |
| `egress` | Squid (built from a digest-pinned `ubuntu/squid`) | The only route out of every fenced network (`browser`, `fetchers`, `jcode_fenced`): public http on 80 and https (CONNECT) on 443, nothing else; resolves DNS itself and refuses RFC1918, loopback, link-local (169.254/16), CGNAT, IPv6 ULA/link-local, single-label and `.local`-style names, and every compose service by name (`deploy/egress/squid.conf`); caches nothing. No source ACL: being on a fenced network is what grants its use. The image build runs `squid -k parse`. | browser, fetchers, jcode_fenced, browser_out |
| `coder-egress` | Squid with OpenSSL (`deploy/Dockerfile.coder-egress`, `deploy/coder-egress/`) | The only way off the box for Coder sandboxes and their gateways. Inherits `egress`'s refusal lists, and also refuses the owner's hostnames as suffixes, the box's public IP, IP-literal destinations, the SNI of owner names and ECH outer names (`ssl_bump peek`, never decrypting) and the cache manager. Squid rewrites a plain-HTTP `Host` header to the URL's host. Download caps 4 MB/s per client, 8 MB/s total (uploads are capped in the gateway; Squid's `client_delay_pools` did not hold them); `maxconn` 64 per client; access log `/var/log/squid/access.log`, rotated at 50 MiB. Its ACL lives in the `coder_egress_acl` volume, written only by `coder-acl` via `docker exec`; it starts as deny for every gateway until the api opens it. Inside that gate, a gateway is let out only by its session's network mode (C2b, `modes.conf`, matched by its fixed `coder_core` address): **Off** nothing, **Code** only the hosts on its list (`dstdomain`, and a peeked SNI that must match too), **Web** any site; an address in no list is refused, and a tunnel ends after an hour (`client_lifetime`). Kept up through an update's quiesce. The api (10.230.0.3) reaches only its public-address lookup while the gate is shut, and any site every refusal lets through while it is open (the MCP `web_fetch`, C3). | coder_core (10.230.0.2), coder_out |
| `rapidocr` | RapidOCR (PP-OCR / ONNX, CPU) | Deterministic OCR: cross-validates the VLM `vision.ocr` extraction (stores a `tool="rapidocr"` row) and backs the direct `ocr` tools (jerv + the jcode sandbox, which reaches it via the api bridge). Default-on; the engine lazy-loads on first call and idle-unloads. See `../plans/RAPIDOCR_PLAN.md`. Also the cameras' **object detector** (`POST /detect/objects`, `deploy/rapidocr/objects.py`): YOLOX-nano (Megvii, Apache-2.0, 3.6 MB, COCO folded to person / vehicle / animal) baked into the image by URL and sha256, on one CPU thread and never the GPU, lazy-loaded and idle-unloaded like the rest; the image build runs it on a committed test picture and fails without a person. The api asks it only for camera frames where something moved (`../plans/LAN_CAMERAS_PLAN.md` W3f). | internal |
| `htmlrender` | headless-Chromium HTML→PNG renderer | Renders model-authored HTML (the canvas `html` op — flowcharts, tables, report cards) to pixels so the PWA never receives live model DOM; Chromium (the pinned stable Chrome headless shell) idle-unloads. Egress-free by network topology. See `../plans/AGENT_CANVAS_PLAN.md`. | render |
| `stems` | Demucs `htdemucs` (PyTorch, CPU; `deploy/Dockerfile.stems`, weights baked in, pinned by checksum) | Splits a song into vocals, drums, bass and other for the song page's Stems tab and `edit_music`'s `remove` (`../plans/YUE2_MUSIC_PLAN.md` §6b). Default-on; one split at a time, the model lazy-loads and idle-unloads, never the GPU. Handed the owner's songs, so it is egress-free. | music |
| `jlaunch` | `jlaunch` control server | Self-serve launcher for long one-shot scientific computations (first spec: the Erdős–Straus census to 10¹²). Clones a code-defined repo read-only, runs it as a supervised job with a live terminal + start/stop/kill, collects the artifact, and mints a public `/results/{token}` share page. Three Erdős–Straus specs ship: the Python census (clones the repo) and **native Rust reruns to 10¹² and 10¹³** (`es-census`, built from `research/es-census` and baked into the image — no clone) whose windowed SPF factorization is complete to √a (fixing the Python path's non-minimal R above ~1.3×10¹¹) and which stream output in bounded memory so they scale past 10¹². A fourth spec, `growbot_heading_walk`, trains a GrowBot walking policy: it clones `github.com/jeffmhopkins/GrowBot_Training`, runs MuJoCo + PPO on every CPU core (no GPU or display), and its download is the run folder (the policy JSON the creature app loads, a browser 3D `replay.html`, evaluation, checkpoints); the repo owns the environment and reward, the spec only runs it. A fifth spec, `growbot_camera_walk`, is the same job on the repo's `configs/camera_walk.toml` (tail first, toward the phone camera's view, steered by heading, speed and camera height), and a sixth, `growbot_look`, runs `configs/look.toml` (turn on the spot, never walk). A spec may name a `live_dir` the job keeps current: the control server serves only plain, allowlisted files from it (never a symlink or a path out of the checkout), and the api shows it on the job screen's Live card (progress, the latest checkpoint's 3D replay under the JShare `sandbox` CSP, the latest weights) and to a debug token (`jlaunch.read`). The finished result downloads straight from the job screen, no share link needed. The PWA's Jobs screen groups specs by category (Math, Robot) and lists runs under their job, numbered per job (v1, v2, …) with an owner note; a job type (`app.jlaunch_spec_archive`) or a single run (`jlaunch_runs.archived`) can be archived to an Archived tab from the rows' swipe-left menu, as on the Chats list, which also holds a run's tap-again delete; the control server keeps each run's record (`job.json`) in its state folder and reads them back on start, so a restart (every Ops → Update) keeps finished runs' results and live folders (a training run's 3D replay) openable; the record is job-writable, so it never decides a path. The api's durable run mirror marks a run the control server no longer knows (one from before records were kept, or deleted on the box) as failed/lost so it can be deleted, and refuses to delete a live run. The control server records a run's end even when reading its files fails, and a live run whose terminal is gone (its end never recorded) is reaped to failed on the next look, so it never sits "running" unkillable or holds a slot. Up to three training-repo runs (`max_concurrent_jobs`) go side by side, since one leaves most of the cores idle while its learner steps. Each has its own checkout, state folder and artifact (nothing shared on disk), and is pinned before it starts to its own share of the physical cores (`sched_setaffinity`, inherited by every process it forks; recorded as `machine.pinned_cpus`), which the training repo sizes its worker processes and learner threads to (keeping the whole machine's simulator count, so a shared run trains exactly as a lone one). One job has at most one live run, so the api's run numbering never races. A built-in math job sizes itself to the whole machine, so it runs alone and nothing starts beside it. A run that cannot be pinned never starts (it fails, saying so) rather than take every core. The pin is cooperative, not a cgroup: a process inside a run could widen its own set, and the runs share one container user, so one could in principle touch a sibling's files; both come from the same training repo, so that is the same trust boundary as before. A 409 says which limit was hit. Default-on; isolated `jlaunch` network, CPU/mem uncapped by design (meant to use the box for hours) — the Python run's worker pool is sized to RAM, not core count, so it doesn't OOM. See `../archive/JLAUNCH_PLAN.md`. | jlaunch |
| `wall` | stdlib Python | Unauthenticated **neural-wall display** for the host's own monitor / a LAN kiosk — host vitals only (GPU %, RAM, power), no DB, its own LAN port :8800; forwards read-aloud to `tts-stt`. Its pet view proxies the api's `/internal/pet*` with the wall's own token (`internal_secrets`, read-only), which opens those routes and nothing else. The owner-phone enrollment screen (`enroll.html` on `:8802`, published to the box's loopback only; the box's browser opens `http://localhost:8802/`, which frames the wall) proxies `/internal/owner-enroll*` with a separate `wall-enroll` token from the `enroll_secrets` volume, which only the api and the wall mount; it shows, closes and rejects, never arms (OWNER_TUNNEL_PLAN §3.5). | internal |
| `growbot` | stdlib Python (asyncio HTTP/1.1 + WebSocket) | The GrowBot desk robot's brain (`growbot/README.md`, `../plans/GROWBOT_PLAN.md`): serves the upstream creature app from `growbot/site`, answers its `/api/*` calls from the box (the api's growbot model lane, `tts-stt` Kokoro and Parakeet, fixed answers for the cloud-only routes), and relays the robot at `/d/<code>`. A PWA-minted ticket buys a per-process `gb_session` cookie; the robot proves itself with its device key. Reads `growbot.token` from `growbot_secrets` (read-only). Bind-mounted `./src/growbot`, no published TCP port: only Caddy's `:8444` site reaches its web side. It publishes UDP `8123` alone, a stateless SNTP responder (one 48-byte reply per well-formed client request, nothing else) that sets a robot's clock before it checks the box's short-lived certificate; LAN only, forward it nowhere (`GROWBOT_NTP_BIND` pins it to the LAN address on a box with a public one). The robot only accepts a reply that echoes its request's random stamp. Its back side is `growbot_lane`, egress-free and shared only with `api` and `tts-stt`. | edge, growbot_lane |
| `tts-stt` | Python + Kokoro + Parakeet (ONNX, CPU) | The box's **speech I/O**, all on :8801: warm text-to-speech (the read-aloud renderer — baked-in Kokoro-82M voices), Parakeet TDT speech-to-text at `/v1/audio/transcriptions` (English only, the box's only STT engine; whisper.cpp was retired, `../plans/PARAKEET_STT_PLAN.md`), and the CED sound tagger. Default-on, every weight baked into the image, so no provisioning step; no GPU device. Kokoro is the sole on-box TTS engine; the browser's native voice is the only fallback. | internal, growbot_lane |
| `adguard` | AdGuard Home (digest-pinned, `deploy/Dockerfile.adguard`) | The **house's DNS**: blocks ads and smart-TV telemetry for every device whose router hands out the box as DNS, and logs which device asked for what (a week). Host network: port 53 on the box's LAN address only (a wildcard bind collides with systemd-resolved), its UI/API on the docker bridge gateway only, behind the `jbrain` user whose password is the api-minted `adguard.token`. The api reads it at `/api/home-network` (and `/api/debug/home-network`). Kept up through an update's quiesce. Answers nothing until the router points at it — `../runbooks/HOME_DNS.md`. | host |
| `camaudio` | go2rtc (stock, digest-pinned, `deploy/Dockerfile.camaudio`) | The cameras' **microphones and speakers** (`../plans/DOOR_TALK_PLAN.md` §2): one go2rtc stream per camera (`cam_<id>`), which the api puts through go2rtc's API (and again each minute) from the camera rows. The api reads a camera's audio from its re-served RTSP with ffmpeg, and plays a saying on the camera's RTSP back channel, which go2rtc's ffmpeg fetches from the api's `/internal/camaudio/clip/*` with Basic `camaudio.token`. Its API is published on the host's loopback only (`127.0.0.1:1984`) for the host-networked `cast` sidecar's live view, behind Basic auth with `camaudio.token` and `local_auth` on; its config and saved streams (each carries a camera's password) are on a tmpfs. `camaudio_secrets` holds that token alone (the api writes it; camaudio and cast read it). A second stream per camera, `cam_<id>_sub` (the camera's 640 x 360 `ch1`), is put the first time the api's motion watcher reads it (`../plans/LAN_CAMERAS_PLAN.md` W3f); go2rtc opens it on the camera only while it is read. | cameras |

**Opt-in — compose-profile guarded (never start on a stock deploy):**

| Service | Profile | Enabled by | Role |
|---|---|---|---|
| `cloudflared` | `tunnel` | `install.sh` (dial-out tunnel mode) | Cloudflare Tunnel connector — public reachability with no static IP / port-forward, works behind CGNAT. See `../runbooks/CLOUDFLARE_TUNNEL.md`. |
| `gufo` | `gufo` | installing a Gufo-engine model (Settings → On-box models, then Ops → Update) | llama-swap fronting Gufo (ROCm, `deploy/Dockerfile.gufo`), the **only** on-box LLM engine (`../plans/GUFO_ONLY_ENGINE_PLAN.md`): Qwen4-35B-A3B and Qwen3.8-Flash-Next with a shared demand-mapped K/V pool, the Q8_0 engram and a q8_0 K/V cache (`../plans/GUFO_ENGINE_PLAN.md`). Started only by `deploy/local-engine.sh`, answering at the `local-llm` network alias; a box with no Gufo model installed runs no local LLM, and there is no fallback engine. The retired `local-llm` and `flash-next` services are gone from compose: Ops → Update removes a box's leftover containers and images (`local_engine_retire`), and the supervisor refuses to start, restart, refresh or rebuild either. Runs as uid 10001 with every capability dropped; `/dev/kfd`, `/dev/dri` and unlimited memlock for ROCm; weights read-only; the `gufo_cache` volume holds its weight-digest and prompt caches. **An update leaves it loaded**, and the open chats with it, when none of its sources, catalog or launch flags changed since the last update that finished (`.jbrain-gufo-built`), its model generates a token, nothing is queued to install or remove, the weekly base-image rebuild is not due, and 30 GB are free with the stack quiesced and the page cache dropped (`deploy/local-engine.sh` `local_engine_keepable`); otherwise it is unloaded before the build and started again at the end. |
| `comfyui` | `comfyui` | `scripts/comfyui-setup.sh` | ROCm ComfyUI serving FLUX.2 [klein] 4B, and the 9B as GGUF Q6_K through the image's bundled ComfyUI-GGUF nodes (gen + edit), beside the loaded LLM, for the Images launcher (`api/images_render.py`), jerv's `generate_image`/`edit_image` and the RPG's painted portraits; Ops → Update syncs its weights (`deploy/image-models-sync.sh`), and Settings → Image models → **Download image model** does the same on demand (the supervisor's `image-provision` one-shot, which then force-recreates the service; Start falls back to it when a stale container won't start). Its own `/free` keeps the unloaded weights in its RAM here (0.7 GB fresh, 8-9 GB after an unload), so the render core restarts it through the supervisor when it still holds over 3 GB after one (`image_gen/comfyui_restart.py`). Renders run one at a time behind the render core's gate (`image_gen/render_gate.py`), which hands over straight to the next waiter and prefers one that reuses the warm weights, passing any other at most twice, so a run of pictures beside a song swaps ComfyUI's model once rather than on every turn. Until the first sampling step, a render with a card (a chat picture or track) says what it is doing there through `image_gen/stage.py`: queued behind which model and how many ahead, freeing the warm model, restarting ComfyUI, and loading the weights with the GB in so far. |
| `gufo-music` | `gufo-music` | Settings → Image models → YuE2's **Download** (an opt-in model); `deploy/gufo-music-service.sh` builds and starts it while a gufo-backed model is installed, and removes it with the last | llama-swap fronting Gufo's stock `audio-generation` server (ROCm, `deploy/Dockerfile.gufo-music`, the runtime pinned by digest): YuE2 3B songs, the process started on the first request and unloaded by the api's render core. Alone with the api on the gatewayless `music` network. `../plans/YUE2_MUSIC_PLAN.md` |
| `jcode` | `jcode` | `scripts/jcode-setup.sh` | Sandboxed coding sessions: xAI's Grok Build (`grok`) CLI against on-box models. `grok`'s `/model` switches live between every installed tool-capable model (plan on the reasoner, execute on the coder) via the api's residency-aware jcode proxy (`api.jcode_llm`), which evicts-to-budget and serializes swaps so one model loads at a time — no unified-memory thrash. KB-blind, resource-capped, on the fenced `jcode_fenced` network: its outbound (git/npm/pip/curl/Node `fetch`, via the proxy env compose sets) goes only through `egress` — public http/https on 80/443. **Git over ssh and any other port are unavailable in sessions**; clone over https. `JCODE_EGRESS_PROXY` can replace squid only with a proxy reachable on `jcode_fenced`: one on the LAN or the host is not, and pointing it there leaves sessions with no outbound at all. **No root in a session:** the control server runs as root, but each session's shell — and every git clone/checkout/reset it runs for the session — runs as that session's own uid (pool 20000–20999), whose checkout `/work/<sid>` and home `/work/.home/<sid>` are 0700; `/work` itself is root 0711 with the agents' `AGENTS.md`/`CLAUDE.md` written there by the server at start. Each new home is seeded with `~/.grok/AGENTS.md` + `~/.claude/CLAUDE.md` (what grok actually reads). A shell inherits no other session's pty or any server descriptor, runs with umask 077, `TMPDIR=~/.tmp`, and a 256-process cap per uid; the container sets `no-new-privileges`. So there is **no `apt-get`/`sudo` in a session** — install into the home instead (`npm i -g` → `~/.npm-global`, `pip install --user`, a binary into `~/.local/bin`, `jcode-grok upgrade`). A shell never sees `JCODE_TOKEN` or the server's other `JCODE_*` settings; stop/delete kill everything running as the session's uid; a preview is served only while the socket listening on the session's port belongs to its uid. Revoking a share link closes the share's open terminals and gives the session a new preview URL on the same port (`POST /sessions/{sid}/preview/rotate`), so a URL the recipient kept stops resolving and any preview WebSocket (HMR) still open on the old URL is closed 4404; every other live share of that session moves to the new URL too; the owner's preview pane shows the new URL once it re-reads the preview status. The session's processes are not killed (the owner shares that shell), so anything the recipient left in the session still runs under its uid; Reset or Delete clears it. Sessions don't survive a control-server restart, so on start it clears every tree, process, shared-temp file and SysV IPC object a previous run's uids left. The model/web/OCR bridge `/api/jcode/llm/*` is reached in-container at `http://api:8000`; Caddy 404s it on the public and LAN sites. See `../archive/JCODE_PLAN.md`, `../archive/SECURITY_REVIEW_FIXES_PLAN.md` S2.1. |
| `mqtt` | `mqtt` | JBrain360 setup | Mosquitto + go-auth broker (auth delegated to the API's `/internal/mqtt-*`) — the MQTT path for phone locations. Its entrypoint waits for the api to mint `mqtt.token`, then runs mosquitto on a copy of the conf carrying it as go-auth's User-Agent, the only credential those routes accept. Image pinned by digest. |
| `mqtt-ingest` | `mqtt` | (with `mqtt`) | Server-side subscriber streaming published OwnTracks fixes into the location hypertable. |
| `sdr` | `sdr` | plugging a dongle in + `Ops → Update` | Software-defined radio: `librtlsdr`/`rtl_fm`/`rtl_power` over the USB tuners, `/dev/bus/usb` passed through and each radio selected by SERIAL (devnum moves on every re-plug). Holds one session PER RADIO — APRS on one dongle and the interactive tuner on another run at once — and a second caller for the same radio is told it is busy, naming it, rather than queued. A session or capture that names no serial opens whatever enumerates first, so it conflicts with every radio. **The signal path is per radio too**, stored on the same `sdr_radios` settings entry as the name and the role: a tuner gain (one of the measured rungs, or `auto`) and an upconverter's offset in Hz. The offset shifts the TUNE only — the dongle is told `f + offset` at `setFrequency` and at `rtl_fm -f`, and every frequency any layer reports back is the owner's. Unset is the behavior this box has always had: the tuner's own loop while listening or logging, `MEASURING_GAIN_DB` while drawing or surveying, and no shift. **Egress-free** on its own `radio` network (`internal: true`) — only `api` joins it. The update path blacklists and unbinds the kernel DVB driver that otherwise claims the dongle. See `../plans/SDR_RADIO_PLAN.md`. |

**Speech-to-text needs no step:** the `tts-stt` container is default-on and its
Parakeet weights are baked into the image like Kokoro's, so a stock box both reads aloud
and transcribes. The api's STT URL is its TTS URL plus `/v1`.

**One-shot (`tools` profile):** `migrate` (`alembic upgrade head`, the only container with DDL rights) · `wipe` (destructive first-install reset, double-guarded).

**Networks:** `edge` (proxy ↔ api ↔ tunnel) · `internal` (the shared backbone) · `jcode_fenced` (egress-free — `internal: true` — isolates the arbitrary-code sandbox: only `jcode`, `api` and `egress` join it; no route to `db`/`worker`/`supervisor`/blobs or the model servers, and outbound only through `egress`) · `fetchers` (egress-free — only `reader`, `byparr`, `api` and `egress` join it, so the renderers that run untrusted page JS reach nothing on the box and the internet only through `egress`) · `jlaunch` (isolates the compute job — only `jlaunch` and `api` join it; the artifact crosses into the blob store via the api, so jlaunch needs no route to `db`/blobs) · `render` (egress-free — `internal: true`, no gateway — so the model-authored HTML that `htmlrender` executes cannot reach off-box; only `htmlrender` and `api` join it) · `coder_core` (`internal: true`, 10.230.0.0/24: the api at .3, `coder-egress` at .2, the Coder gateways from .32/27) · `coder_out` (`coder-egress`'s internet side, nothing else joins it) · `jbc<sid>` (one per Coder session, supervisor-created, `internal: true`, a /28 from 10.231.0.0/16: the gateway and its sandbox).

**Volumes:** `blobs` (content-addressed attachments) · `adguard_conf`/`adguard_work` (the house DNS's config and its week of query log) · `db_data` · `caddy_data`/`caddy_config` · `embed_models` · `tiles` (basemap cache) · `jcode_work` (per-session scratch checkouts, never backed up) · `jlaunch_work` (job checkout + scratch, kept until the owner deletes the run) / `jlaunch_artifacts` (both never backed up) · `growbot_secrets` (`growbot.token` alone; the api writes it, `growbot` mounts it read-only) · `internal_secrets` (the api-minted tokens of the `/internal` callers; the api writes it, `wall` and `mqtt` mount it read-only; never backed up, re-minted into an empty volume on the api's next start) · `coder_egress_acl` (`coder-egress`'s ACL, rewritten from live state; not backed up) · `coder_secrets` (the Coder relay key `relay.token`, mounted by the api alone at `/var/lib/jbrain/coder_secrets`, since anything holding it could forge any session's relay secret; not backed up). Host binds: `./backups`, `./local-models`, `./comfyui-models`, `./searxng` (SearXNG config), `./db-init` (Postgres init scripts), and the read-only source mounts `./src/growbot`, `./src/deploy/wall`, `./src/deploy/tts-stt` and `./src/deploy/mosquitto`.

**Pinned Chrome.** Every sidecar that renders pages a model or the open web wrote
(`htmlrender`, `browser`, `reader`) runs the same Chrome for Testing build, pinned with a
sha256 per artifact in `deploy/chrome/chrome-for-testing.json` and installed by
`deploy/chrome/fetch.py` at image build. Their base images lag Chrome's weekly security
releases by months (Playwright bundles a pre-stable branch build, the reader image froze in
2024), and the weekly base-image refresh cannot help because those bases are pinned. To
pick up a Chrome security release: set `version` to the current Stable from
`https://googlechromelabs.github.io/chrome-for-testing/last-known-good-versions.json`,
download the four zips that file's `-with-downloads` twin lists for linux64 and linux-arm64,
record their sha256s, and merge; the next Ops → Update rebuilds the three images.
`backend/tests/unit/test_chrome_pin.py` keeps a sidecar from drifting back to its own browser.

**Coder sandbox runtime (host side, `../plans/CODER_SESSIONS_PLAN.md` C0).** Ops → Update
runs `deploy/coder-runtime.sh` after the stack's `up -d` (the first deploy needs two
updates: one lands the call, the next runs it). It installs gVisor's `runsc` at a pinned
release, checked against a pinned SHA-512, as `/usr/local/bin/runsc`, merges the `runsc`
runtime into `/etc/docker/daemon.json` (with `--systemd-cgroup` under Docker's systemd
cgroup driver) and reloads Docker (never a restart); writes the host slice
`jbrain-coder.slice` (systemd nests it as `jbrain.slice/jbrain-coder.slice`; every Coder
container runs under it) and a oneshot unit, ordered before `docker.service`, that drops
all INPUT arriving on interfaces `jbc+` in both iptables and ip6tables; and builds the
coder image `jbrain2-coder:local` from `deploy/Dockerfile.coder` (with the gateway image
beside it, and `jbrain2-coder-desktop:local` from `deploy/Dockerfile.coder-desktop` built
on top of it, C6a, only when the same run built the session image). It never fails the update:
when anything is missing it logs `[coder] runtime missing (reason)` and Coder stays off.

**Coder sandbox runtime (supervisor and api side, C0).** The supervisor answers
`GET /coder/runtime` from `docker info` live (`runsc` registered, systemd cgroup driver,
cgroup v2) and runs the fixed build-speed probe (`POST /coder/probe`, then
`GET /coder/probe/{id}`; `supervisor/src/supervisor/coder.py`): the coder image's
`/usr/local/bin/coder-probe` once under `runsc` and once under `runc`, each with no network,
under `jbrain-coder.slice`, 256 pids, 4 GB, no capabilities (but `SYSLOG` under runsc,
where gVisor's dmesg is virtual), labeled
`jbrain.coder.kind=probe`, killed at 20 minutes and removed once read; leftover probe
containers are removed when the supervisor starts. Only a supervisor-minted probe id
reaches docker, and only the probe's last stdout line is read back, capped at 64 KiB and
re-built by schema. The api reaches both through the debug token only (scope
`coder.probe`, `jbrain/coder/supervisor.py`; `../runbooks/DEBUG_ACCESS.md`); the Ops
"Sandbox runtime" line lands with C4. `/coder/runtime` now also reports `input_rule` (the
`jbc+` INPUT drop in both families) and `slice` (`jbrain-coder.slice` active).
The desktop probe (C6a; `POST /coder/desktop-probe`, then `GET /coder/desktop-probe/{id}`;
`supervisor/src/supervisor/coder_desktop.py`) runs the desktop image's
`/usr/local/bin/coder-desktop-probe` once under `runsc` on a throwaway internal network
`jbcdp<8 hex>`, with a read-only root, 3 GB, 512 pids and no capabilities in
`jbrain-coder.slice`, samples its memory from the host, and removes the container and the
network after (and on supervisor start, by the `jbrain.coder.probe=desktop` label). It
starts only after the smoke's host check, under the smoke's create lock, and when the
coder memory budget has room for it beside the live sessions (409 otherwise). The desktop
image carries its own `jbrain.coder.build` label, so a Chromium bump never marks a plain
session stale.
The image re-encode (C6b; `POST /coder/reencode`, the PNG as the body, answered with
a PNG; `supervisor/src/supervisor/coder_reencode.py`) runs the session image's
`/usr/local/bin/coder-png-decode` once per image (a desktop screenshot, or an image the
owner attached in any session) under `runsc` with no network, no
capabilities, 512 MB, 128 pids and one core in `jbrain-coder.slice`, killed at 30 s, at
most two at once (a third waits 10 s, then 503; a docker failure is 502); the PNG goes in by `put_archive`, the pixels come out on stdout, and the
supervisor writes the PNG the model gets. Leftovers are removed on supervisor start by
the `jbrain.coder.reencode` label. A desktop session's gateway runs with `CODER_DESKTOP=1`,
which raises its completion body cap to 24 MiB and lets only two completions wait, and
answers `GET /vnc` on `:8090` (a 404 on every other gateway): the desktop's VNC stream,
relayed from the relay's `/vnc` (a WebSocket onto x11vnc on the sandbox's loopback) with a
256 KiB frame cap, two sockets, and per-session budgets of 8 MiB/s down and 256 KiB/s up.
The api's `POST /api/coder/sessions/{sid}/vnc-ticket` mints a one-time, 30-second ticket the
viewer redeems as the first message on `/api/coder/sessions/{sid}/vnc`
(`backend/src/jbrain/coder/vnc_bridge.py`).

**Coder C1 (supervisor, gateway, image).** `POST /coder/smoke` starts a detached one-shot
(`supervisor/src/supervisor/coder_smoke.py`): a `jbc<sid>` network, a 4 GB loop disk under
`/var/lib/jbrain/coder/{img,mnt}`, the gateway and a gVisor sandbox; killed at 45 minutes,
it tears itself down. `GET /coder/smoke/{sid}` reads it, `DELETE` removes it.
`GET /coder/list` lists every `jbrain.coder` container and network (the api's ledger sweep
reads it), and `POST /coder/egress_acl` writes `coder-egress`'s public IPs and open/deny
state. Host steps (loop disks, mounts) run in a privileged helper pinned by digest
(`deploy/host-helpers.sh`). The per-session gateway `jbc-<sid>-gw` (`deploy/Dockerfile.coder-gw`,
`deploy/coder/gateway/gateway.py`, stdlib Python) is the sandbox's only peer: `:8080` serves
four exact method+path pairs onto the api's `/api/coder/llm/v1/*` and `/api/coder/mcp` with the
session's bearer, body caps (8 MiB model, 256 KiB MCP), one request in flight and four waiting
per lane (the MCP stream its own lane), the api's answer read into a 32 MiB buffer and a
sandbox reading under 64 KiB/s cut; `:3128` forwards only to `coder-egress`, capping uploads
at 1 MiB/s per session. Read-only root, `cap_drop: ALL`, uid 10001, 256m, 128 pids, 1 CPU.
The coder image gains `coder-smoke` (`deploy/coder/coder_smoke.py`) and
`/opt/coder/opencode.json` (OpenCode 1.19.6); after any OpenCode bump, re-record the tool
set with `scripts/coder-record-tools.sh` (`backend/src/jbrain/coder/opencode_tools.json`), and
check the compaction prompt `request_check.is_compaction` matches. Its 64k `limit.context` is
only a fallback: a session's `coder-relay` overlays the window the supervisor passes as
`CODER_CONTEXT` (the api's `POST /coder/session` `context`, the jcode slot's cap, up to 1M).

**Coder C2 (sessions).** The supervisor's `POST /coder/session` builds a session (its disk
under `/var/lib/jbrain/coder/{img,mnt}`, the `jbc<sid>` network, the gateway, then the gVisor
sandbox running `coder-relay` on `:7000`, reachable only from its own gateway);
`POST /coder/session/{sid}/stop` removes the containers and network and keeps the disk;
`DELETE /coder/session/{sid}` also removes the disk; `GET /coder/session/{sid}` reads its
state, disk use and whether its build label is current. `POST /coder/budget` sets
`jbrain-coder.slice`'s `MemoryMax`, `POST /coder/limits` takes the api's live-session and disk
caps, and `DELETE /coder/disk/{sid}` removes an orphan disk. The gateway gains a `coder_core`
listener on `:8090` (`/relay/cmd`, `/relay/upload` for a chat attachment, `/relay/desktop` for Jerv's desktop tool on a desktop session, and the `/pty`
WebSocket onto the relay), admitted only with
the session's relay secret (`X-Coder-Relay`), an HMAC under the api's `coder_secrets` key.
`coder-runtime.sh` builds both coder images with `--build-arg CODER_BUILD=<sha256>` over
`Dockerfile.coder`, `Dockerfile.coder-gw`, `deploy/coder/` and `opencode_tools.json`, so both
carry `jbrain.coder.build`; the api's sweep stops a session whose containers' label no longer
matches the images'. Settings → **Reset** (`deploy/reset-inner.sh`) removes every
`jbrain.coder` container, every `jbc<sid>` network and every disk image, through the same
privileged host helper.

**Coder C2b (network modes).** `app.coder_sandboxes` carries each session's `network_mode`
(`off`, `code`, `web`) and `extra_hosts`; the Code host list is the owner setting
`coder_code_hosts`. The api pushes the whole table to the supervisor's `POST /coder/egress_modes`
(`supervisor/src/supervisor/coder_netmode.py`), which renders it against docker's live
gateways (a stale address dropped, a smoke given its own list) into `coder-egress`'s
`modes.conf` through `coder-acl.sh modes`, before each new gateway starts and on every sweep.
A Code session's list also carries its repo URL's host, and an Off session is rendered as
Code with that host alone while its create's clone runs, then cut back. A narrowing change
asks the session's gateway to end its open `:3128` tunnels and refuse new ones for 5 s while
Squid reloads (`POST /egress/cut` on `coder_core`, behind the relay secret); the api cuts
once more after that hold. The api refuses the MCP
`web_fetch` and `web_search` per mode. OpenCode's `@opencode-ai/plugin` is installed into the
image at build and seeded by `coder-relay`, so a session in Off starts.

**Coder C3 (the bridge).** `coder-relay` bridges OpenCode's ACP (`opencode acp`, started on the
first `/relay` connection) onto a numbered replay buffer of 128 MiB, so a client reconnects
from any sequence; it also serves `/preview/<port>/…` (5173-5199, GET/HEAD/POST) from a dev
server on the sandbox's loopback. The gateway's `coder_core` listener adds `/relay` (two
sockets a session, 8 MiB frames, byte and frame rates) and `/preview/<port>/…` (cookies,
auth, forwarding and `X-JBrain-*` headers stripped), and its `:8080` lane **holds** an `/llm`
request while the api is unreachable or answers `503 X-Coder-Hold: update|reattach|busy`,
retrying every 5 s for up to 3 h (an unmarked 503 for 2 minutes). The api's Coder runner is the
ACP client: a Coder chat's `/chat` turn runs in the sandbox under run kind `coder` (which the
stranded-run reapers skip), detaches at an api shutdown and reattaches at the next start. The
api polls the supervisor's `GET /update/status` and closes Coder admission while an update
runs; the update's engine unload waits up to 5 minutes for Coder completions
(`local-llm-unload --wait-for-coder`, or `local-llm-keep` when Gufo stays loaded, run inside the api container because
`GET /api/coder/llm/inflight` answers loopback only; an old api image without the flag gets
the plain unload). The MCP `web_search`
runs on SearXNG with no hosted tier, and `web_fetch` leaves from the api through
`coder-egress`, which admits the api (`10.230.0.3`) through its gate while `open`, after every
refusal; each is capped 100 a day per session and 300 across Coder.

## The on-box GPU / local-model side

Optional services share the host's single AMD **Strix Halo** iGPU
(`gfx1151`) — each joins the host's `video`/`render` GIDs to open
`/dev/dri/renderD128`, runs `seccomp=unconfined`, and is off unless the operator
opted in. Full runbook: `../runbooks/STRIX_HALO_SETUP.md`; prompting behavior:
`MODEL_PROMPTING.md`.

- **`gufo`** — the sole on-box LLM engine: Gufo (ROCm) under **llama-swap**, serving
  Qwen4-35B-A3B and Qwen3.8-Flash-Next (`../plans/GUFO_ONLY_ENGINE_PLAN.md`). The **app**
  (`jbrain.llm.residency`) is the sole evictor, freeing what it must to hold a free-RAM floor
  before each load. Serves the text tiers only — transcription is the `tts-stt` service
  below. The Standard (`local-llm`, llama.cpp on Vulkan) and Pooled (`flash-next`) engines
  were retired on 2026-12-22.
- **`comfyui`** — ROCm (needs both `/dev/kfd` and `/dev/dri`, plus
  `HSA_OVERRIDE_GFX_VERSION`). Its image, `jbrain2-comfyui:local`, is kyuz0's pinned by digest
  with one file rebuilt: the ROCm runtime, carrying Gufo's queue-residency patch so a render
  beside Gufo keeps its GPU queues resident (`deploy/Dockerfile.comfyui`); Ops → Update builds
  it while image generation is on. It runs with `GPU_MAX_HW_QUEUES=1` (two of the GPU's eight compute queues, leaving room beside Gufo). Serving FLUX.2 [klein] 4B for generate and edit,
  co-loaded beside the LLM under a memory budget and a floor watchdog, kept warm
  for the owner's keep-warm time after a render (default 5 minutes), then freed. Emits live `b_preview` frames. Ops → Update runs
  `deploy/image-models-sync.sh`, which prunes retired weights and downloads missing
  ones. See `../runbooks/STRIX_HALO_SETUP.md` ("Image generation").
- **`tts-stt`** — Parakeet speech-to-text on the CPU (plus warm TTS) so transcription
  works without local LLMs; loaded on the first clip, unloaded after idle minutes. Read-aloud renders with **Kokoro-82M**
  (Apache-2.0, natural) — the sole on-box engine, baked into the image and offered as
  `kokoro-<voice>` picks in Settings via the warm-model seam, no provisioning step. A box
  without the Kokoro weights simply lists no Kokoro voices and read-aloud falls back to the
  browser's native voice (the only fallback).

Every LLM call goes through the LLM adapter to the box's own models on the Gufo engine;
there is no cloud provider and no fallback engine. Which
model runs each task is chosen in **LLM Settings**.

## The apps

### PWA — the owner app (`frontend/`)

React 18 + TypeScript on **Vite**, an installable **offline-first PWA** (Workbox
service worker, `autoUpdate`; hourly foreground update check). Auth is an
httpOnly session cookie (`__Host-jbrain_session` whenever cookies are Secure, so a
sibling subdomain such as a jcode preview can't set or shadow it; an older
`jbrain_session` cookie is re-issued under the new name on its next request; two legacy
values in one request — a tossed duplicate — authenticate nothing). The api's `SameSiteGuard`
(`api/same_site.py`) refuses any cookie-bearing request or WS handshake whose
`Sec-Fetch-Site` is `same-site` / `cross-site` (only the Gmail OAuth callback admits a
cross-site navigation, plus a top-level one onto a jlaunch live file, which is how its
sandboxed replay page reloads itself) or, without fetch metadata, whose `Origin` differs from `Host` —
except the token-in-URL GETs that never read the cookie (the ICS feed, the share pages);
the WS `origin_allowed` gate fails closed the same way. Caddy's app sites send
`frame-ancestors 'self'` / `X-Frame-Options: SAMEORIGIN`. Any 401 drops to login. Mobile-first: a persistent home
stream + segmented **omnibox** (capture a domain-tagged note *or* talk to an
agent), a swipe-up **card launcher**, and slide-in reading layers
(note → entity → wiki). Offline capture uses an **IndexedDB outbox**;
`POST /api/notes` is idempotent on `client_id`, so an interrupted sync just
re-sends. The api client is a single hand-written fetch wrapper
(`frontend/src/api/client.ts`); streaming (agent/intake chat) is SSE, live logs
and location are `EventSource`/WebSocket.

It is a **multi-entry build** — three separate bundles plus two guest surfaces:

| Bundle / surface | What it is |
|---|---|
| Owner app (`index.html`) | The full PWA below. |
| **Debug console** (`debug-console.html`) | Token-authed, throwaway debugging page (no service worker). See `../runbooks/DEBUG_ACCESS.md`. |
| **Coder desktop viewer** (`coder-vnc.html`) | noVNC for a Coder session's desktop, framed by the session screen. Caddy serves it under `sandbox allow-scripts`, so it runs with an opaque origin and no cookie; it signs in with a one-time ticket. Built after the app by `vite.vnc.config.ts` with its script inlined, because an opaque origin's fetches carry no client certificate for the owner site. |
| `/jcode/s/{sid}` | Scoped guest view of a single shared code session. |
| `/results/{token}` | Public results page for a finished jlaunch run — headline block + machine specs + artifact download, no login. |
| `/intake/...` | Guest guided-intake stepper (redeems a link secret, submits a conversation). |

Owner-app screens, grouped:

- **Knowledge** — Home stream + omnibox, Search, Note view + Analysis tab, Entity page / Entity list / ego-Graph, Wiki landing + reader + Talk, Review inbox.
- **Authoring / agent** — Full Brain / Research chat (the persona surfaces, with Sessions + Proposals side panels), Lists + list detail, Calendar/Appointments, Image gen/edit, Tasks (scheduled agent runs), Intake links.
- **System** — Ops (health/metrics/restart/logs/update/export/import), Automations + Runs (the workflow surface), Data, Location (Devices/Timeline/Map, pairing, geofences, digest), Settings, LLM Settings, jcode launcher + session (xterm terminal + dev-server preview), Jobs launcher (the tile was "Math") + job (Overview/Terminal/Result tabs — live xterm, start/stop/kill, sharelink).

### JBrain — the Android app (`android/`)

The web app in a phone shell (`com.jbrain.app`, Android 13+), for the owner's own phones
(`../plans/ANDROID_APP_PLAN.md`, `android/README.md`). It pairs by scanning the code Settings → Devices
shows, then loads the owner site in a WebView through a proxy inside the app that dials the box's `:8443`
on the home network. The system back button drives the page's own layers through `window.__jbrainBack()`
and does nothing when nothing is open. CI builds it unsigned; every update signs the latest with the box's
own key, and Settings → Devices offers it for download and, inside the app, as an update. Away from home it can't reach the box yet, and it has no
notifications or location reporting yet; those are later waves. No Google Play Services, no Firebase.

It replaced JBrain360, the family location app; its code and the family map are deleted. A phone that still has the old app
installed keeps reporting to `/api/owntracks` until it is revoked.

## Functions baked into the box

### The agent (Full Brain) — personas & tools

Personas (`backend/src/jbrain/agent/agents.py`, each a `.prompt` sidecar); an
`AgentProfile` = system prompt + tool allowlist + `reads_knowledge_base`:

| Persona | Role | Scope |
|---|---|---|
| **curator** | Default Full Brain agent — the **only** KB-reading persona | Every in-scope knowledge tool, RLS-narrowed to the session's domains. |
| **teacher** | Socratic tutor | No tools, no retrieval. |
| **jerv** | Sandboxed web chatbot (the approved web-egress exception) | Web + `browse` (a browser sub-agent that sees only the goal and the pages; its answer returns as quoted data) + weather/hurricane + image/media + `spawn_subagent` + host metrics. **No KB.** |
| **archivist** | Gmail triage/organizer | `gmail_*` + an owner-only cross-session memory. **No KB**; present only when Gmail is configured. |
| **minecraft_dave** | **Minecraft_Dave** — the owner's Minecraft helper for the family Bedrock server (`../plans/MINECRAFT_BEDROCK_PLAN.md` §P1). Each chat is about one player (default: the owner's gamertag setting) | `mc_*` (server status, players and play history, worldgen `locate`, world info; that player's goals, progress log and line-level memory with history, over owner-only tables) + web search/fetch + `calculate`/`run_python`. **No KB**; player-authored text arrives fenced. |
| **traveller_rules** | **Traveller rules** — the owner's Traveller (Mongoose 2e) rules companion, picked in Research. The `rules` books on the box join its prompt at `/chat` time, whole when they fit half the turn's window, else as their contents | `rpg_characters`, `rpg_campaigns`, `rpg_game_log` (read as the table knows them), `traveller_rules_search`/`traveller_rules_read`, `rpg_character_describe` (a character's `look` or `history` only, on a `/chat` turn the owner typed) + `calculate`/`run_python` + `current_time`. **No KB, no web**; game text arrives fenced. |
| **note_ingest** | The note conversation — a captured note as turn 0, opened by the `note_converse` action. Never picked by the owner, and now enforced: `ENGINE_ONLY_PERSONAS` keeps it out of `OWNER_AGENTS`, so the session/task routes 422 it. Its threads are listed on the PWA's Full Brain tab | Seven, by a closed allowlist (never the curator wildcard): `resolve_entity` + `close_reading` + `assert_fact` bound to the one note, `ask_owner`, and `find_entity` / `read_entity` / `current_time`. **KB read** narrowed to `(note_domain, 'general')`. |
| **intake** | Guided-intake interviewer, run by a **non-owner** | **No tools, no KB** — capture is the server's job. |
| research / review / summarize | The closed sub-agents `jerv` can spawn | Web-only or no tools; always leaves. |

Tools are `.tool` files (`backend/src/jbrain/agent/tools/`) with handlers in
`*tools.py`, assembled by `toolregistry.py`. Groups: **knowledge read**
(`search`, `read_note`, `read_entity`, `find_entity`, `read_wiki`) · **staged
graph/wiki writes** (`propose_correction`, `propose_merge`, `relate`,
`file_correction`, `request_rebuild` — never direct edits) · **episodic memory**
(`remember`/`recall`) · **lists** · **appointments** · **location** (firewalled:
`where_is`, `location_history`, `nearby_now`, `save_place`, …) · **weather**
(`weather`: forecast, `when: past` archive — full past-weather aggregates with
on-box heat-index compute — and `when: storm` hurricanes) ·
**image** (`analyze_image` — a vision read; generation/editing lives in the
Images launcher, `api/images_render.py`, not in an agent tool) ·
**media** (`transcribe`, `analyze_video`, `analyze_stream` — the last reads a video
URL, live or on-demand, via yt-dlp + ffmpeg; a second SSRF-guarded outbound leg) ·
**Gmail** (`gmail_*`) · **web**
(`web_search`/`web_fetch`) · **sub-agents** (`spawn_subagent`) · **planning**
(`plan`/`update_task` — a per-conversation plan of tasks jerv works across
turns once the owner approves it, auto-continued between tasks; see
`../plans/JERV_PLANS_AND_TASKS_PLAN.md`; a research plan files its report with
`save_report`) · **news briefing** (`news_briefing`) · **research reports** (`research_report` + show/remove — the stored
report library) · **news / reference** (`news`, `science_search`, `image_search`,
`grokipedia`, `public_records`, `portal_search`) ·
**canvas / draw** (`canvas`, the one figure tool: pages, photo markup and its own
`show`, charts included) · **external video**
(`external_video` with show and channel actions, + remove) · **ocr** (deterministic
RapidOCR text extraction) · **health
lookups** · **host telemetry** (`query_server_metrics`) · `current_time`.

### Knowledge pipeline (`backend/src/jbrain/analysis/`)

`note saved → extraction (+ attachments) → chunking → embeddings + tsvector →
pending_integration → note_converse`. `note_converse` opens an agent conversation
with the note as turn 0 (body + each attachment's machine-read text, marked) and the
agent RECORDS what the note means through two write tools — `resolve_entity` and
`close_reading`. Both commit through the deterministic core: layered entity
resolution (exact alias → relationship hop → embedding → one batched
`entity.disambiguate`), fact upsert, the durable predicate-alias collapse, the domain
floor/ratchet. **Supersession** retires prior functional facts (newest-wins) and what
it did unasked is reported back to the agent; the deterministic EMR importer, which
has no agent in the room, files held / ambiguous / low-confidence / truncated items
into the **review inbox** instead. **Hybrid search** (pgvector dense + FTS, RRF-fused,
always domain-scoped) backs the `search` tool. See `ANALYSIS.md`, `entity.md`.

### Workflow engine (`backend/src/jbrain/workflow/`)

The Phase-5 `event → trigger → pipeline → action → run` spine on Postgres.
`events.py` emits, `dispatcher.py` fans to enabled triggers (fail-closed domain
auth, registry-only actions), `scheduler.py` is the time-driven twin, `runlog.py`
is the run log, `automations.py` projects it into the Ops "Workflow" screen with
enable/disable. Seeded actions: `ingest_note`, `embed_note`, `ocr_attachment`,
`consolidate_predicates`, `sync_predicates` (migration 0200 un-seeded
`integrate_note` with its producer); `note_converse` and the post-Phase-4 actions
live in the in-code registry only. In-code scheduled
**sweeps** (schedules seeded, mostly disabled, Ops-fireable): the reconciler
backfills, `purge_deleted_artifacts`, `geofence_sweep`, the hygiene trio
(`entity_hygiene` / `reembed_stale` / `tag_consolidate`), `triage_inbox`, and the
wiki actions (`wiki_refresh` / `wiki_rebuild` / `wiki_reindex` / `wiki_prune`).

### Wiki (`backend/src/jbrain/wiki/`) — Phase 6, in progress

Machine-written only. `WikiBuilder` scans the dirty-bit, sources each entity's
citable facts, writes type-guided single-domain sections as append-only
revisions with clause-level citations + wiki links, per-section embeddings, and a
lead blurb. Prose comes from an injected `Rewriter` (stub in tests, `LlmRewriter`
live behind a grounding gate + build budget). **Talk** is an owner-only editorial
board per article; the Editor agent can enact corrections *only* through the
sanctioned write tools — corrections flow through notes, never direct edits. Plan:
`../plans/PHASE6_WIKI_PLAN.md`.

### Structured records

Everything traces to a note: **lists** (`lists`/`list_items`, agent-managed) ·
**appointments** (proposed during integration, published as a read-only **ICS
feed**) · **lab results** (typed rows from lab attachments, `health` domain) ·
**location fixes** (Timescale hypertable per subject; PostGIS geofence
transitions emit workflow events).

## Operator surface

- **`deploy/install.sh`** — barebones Ubuntu → running stack: installs Docker,
  places the source at `/opt/jbrain2/src`, prompts for domain / access mode
  (direct Let's Encrypt vs Cloudflare Tunnel) / LLM keys, generates secrets,
  **builds from source**, installs the nightly backup cron.
- **`jbrain`** (host CLI, `deploy/jbrain`, shares code with the supervisor):
  `status` · `restart [svc]` · `logs [svc]` · `up` / `down` · `update` (backup →
  git reset → rebuild → migrate → restart) · `reset-owner-key` · `backup` /
  `restore` · `enable-lan` · `enable-local-models [ids]` ·
  `enable-jcode-preview [host]` · `strix-halo-host-setup`. Opt-in features off
  the main CLI: image-gen (`scripts/comfyui-setup.sh`), jcode
  (`scripts/jcode-setup.sh`), tunnel (chosen at install), and the debug console
  (`scripts/debug-connect.sh`).
- **Backups** (`deploy/backup.sh`, nightly cron + before every update/import/reset):
  `backups/jbrain-<stamp>.dump` (pg_dump) and the sidecar `backups/jbrain-<stamp>.blobs`
  naming the attachments that dump restores with. **Attachments are backed up
  differentially**: every backup copies only the files the shared `backups/blobstore/`
  lacks (or whose size or mtime changed) and writes `backups/blobs-<stamp>.list`, a
  manifest of exactly what the volume held (`<size> <mtime> <path>` per line); the
  sidecar says `store:<stamp>`. A nightly full tarball of every attachment kept fourteen
  copies of a growing video library (249 GB, 2026-12-21). An **update's** backup is the
  dump and the pairing keys (`db-only`, which restore treats like `none`) unless the newest attachment
  backup (manifest or old tarball) is over 36 h old. The first store backup copies every
  attachment once (~40 GB, uncompressed) while the old tarballs age out. Uploads still
  under their `.tmp` names are skipped, and a failed attachment sync keeps the dump as
  `db-only` rather than lose it, and fails the backup (so reset and import stop before
  wiping the volume) except for an update's. One backup or restore runs at a time
  (`flock backups/.backup.lock`; a second one waits and says so), so none prunes
  another's copies. Stamps are **UTC** (`date -u`), whichever of the host cron or the
  UTC updater container wrote them. **Nothing is final-named until it is whole**: dump
  and manifest are written as dot-prefixed `.tmp` files and renamed only once their step
  succeeded (stale `.tmp`s and store `.part`s are cleared after a day), so a failed
  pg_dump never lands as a 0-byte "newest" backup. **Retention is by stamp**, run before
  writing (so a full disk recovers) and after: every backup from the last 48 h, then the
  newest per calendar day back 14 days (`KEEP_DAYS`), the rest deleted with their
  sidecars and manifests; a `db-only` dump never takes its day's slot. Store files no
  kept manifest names are then deleted, which is how a deleted attachment leaves the
  backups. `restore.sh <stamp>` checks every file the manifest names is in the store at
  its size before touching anything, then rebuilds the volume from it, its shard
  directories owned like the restored files so uploads keep working; with `none`,
  `db-only` or a missing manifest it leaves the volume as-is rather than wipe it. Dumps
  from before the store pair with a full `blobs-<stamp>.tar.gz`, which restore still
  extracts and pruning keeps while a kept dump needs it. Every backup also saves the owner
  tunnel's two CAs and the Android app's signing key as `owner-keys-<stamp>.tar` (root-only, pruned with its dump), and restore
  puts them back, so paired phones survive a rebuilt box. **Export leaves them out**: any owner
  session can download it. An import keeps the box's own.
- **Supervisor + Ops screen** — per-container health, restart, live log tails,
  and the update / export / import flows (a detached one-shot updater container
  that survives the stack restarting beneath it). See `../runbooks/OPERATIONS.md` and the
  `../runbooks/` set.

Owner root of trust is the printed **owner key** (hash-stored, shown once);
recovery is `jbrain reset-owner-key` over SSH. All data isolation is Postgres
**RLS** across `subjects` / `principals` / `domains` — see `ARCHITECTURE.md`.
