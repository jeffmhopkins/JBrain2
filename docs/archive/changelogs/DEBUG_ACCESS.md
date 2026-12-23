# DEBUG_ACCESS — what changed when, up to 2026-12-23

> **Status:** Superseded by git history · 2026-12 — this was the running log in the header of
> `../../runbooks/DEBUG_ACCESS.md`, moved here whole and in its order (newest first). It records
> past edits: where the two disagree, that doc is right.

`PUT /llm/engine-thinking/{engine}` `{"level"}` sets the engine's one reasoning level for every task, replacing the per-task and per-tier `PUT /llm/engine-effort/{engine}` (gone)

Prior: The video probe answers `timings` per stage and `source_bytes`

Prior: A debug token minted in the Android app names the box's public address, never the app's own `owner.jbrain.home.arpa`; with no reachable address minting is a 422.

Prior: The PWA side moved to **Settings → Access → Debug access for Claude** (DESIGN.md "Settings → Access"): a blank name mints as *Claude · Dec 22, 9:31 PM*, each token is a row with an on/off switch (suspend and resume) and a two-tap ✕ (revoke), *Revoke all* revokes every live one, and the one-time payload shows under its new row.

Prior: `GET /owner-ca` reads the certificate the Android app bakes in.

Prior: `POST /tool-eval`'s probes list on Box vitals as **Tool eval** under Jobs, each with its case as the purpose, not as chat turns.

Prior: `/complete`, `/complete-async`, `/tool-probe` and `/replay` list their calls on Box vitals under the first two lines of their `user_text` (`model_calls.mark_preview`), so the owner can tell one probe from another.

Prior: **Whisper is retired** (`../../plans/PARAKEET_STT_PLAN.md` R1): `/disk` no longer lists `whisper-models`, the tts-stt build arg is `TTS_STT_BASE`, and SDR captures transcribe on Parakeet.

Prior: **The llama.cpp-only routes are deleted** (`../../plans/GUFO_ONLY_ENGINE_PLAN.md` W2): `/llm/kv-prefix` (GET, DELETE, `/budget`, `/conversations`, `/slot-idle-timeout`), `GET /llm/slot-pin-leaks` and `POST /llm/slot-probe` are 404; `GET /llm/engine` loses `perplexity_running`, `flash_model` and `flash_models`; a Gufo entry's `parallel-slots` and `context-window` are fixed (409 on a change); `GET /llm/gufo-cache-log` no longer answers 409 off Gufo.

Prior: `POST /growbot/dream-art` measures the GrowBot dream painter (`../../archive/GROWBOT_UPSTREAM_CATCHUP_PLAN.md` U4), and `POST /growbot/upstream/site` turns on the read of growbot.dev itself (U5). Also `GET /chat-relays` reads where each message between the owner's chats stands.

Prior: **Gufo is the only on-box engine** (`../../plans/GUFO_ONLY_ENGINE_PLAN.md`): `POST /llm/perplexity` and `GET /llm/perplexity/status` are retired with the Pooled engine; `/refresh`, `/rebuild`, `/start` and `/restart` refuse `local-llm` and `flash-next` (404) and Ops → Update removes their leftovers; `POST /llm/engine` accepts `gufo` alone, with no fallback engine.

Prior: `PUT …/cache-ram` sizes the memory for chat checkpoints.

Prior (2026-12-21): The image probes no longer name a launcher-only model: the NSFW klein pair is retired, so either id is an unknown-model 400.

Prior: `GET /update/runs` lists every past update (start, finish, `duration_s`) off the updater containers the box keeps, and `GET /update/runs/{name}/log` returns one run's timestamped log tail and its `steps`, each `[update]` line timed to the next (`debug-connect.sh update-runs`, `update-steps`); `GET /update/status` gains `started_at` / `finished_at`.

Prior: `GET /llm/cache-trace` reads, turn by turn, what each on-box conversation read fresh and Gufo's verdict on why, and `GET /llm/gufo-cache-log` parses Gufo's own cache log lines; a Gufo entry's extra args take `--log-level info|debug`.

Prior: `POST /tool-eval` cases can name wrong first moves (`avoid`) and fix how helpers run (`helpers`), with 20 helper cases added.

Prior: `GET`/`PUT /coder/jerv-desktop` reads and sets the Coder desktop session Jerv may use as its browser (`{"sid": ...}` or `null`; 404 for no such session, 409 for one without its desktop; `../../plans/JERV_DESKTOP_PLAN.md`).

Prior: A Gufo entry's extra args take patch 0007's MTP ceiling and gates (`--mtp-draft-max`, `--mtp-gate`, `--mtp-alone-gate`, `--mtp-sampled-gate`, `--mtp-batch-drop`), to sweep them on the box.

Prior: A Gufo entry's `--speculative` extra arg takes `mtp` or `off` (Gufo's own word; `none` was refused at launch), and Gufo has no draft-depth flag.

Prior: On a kernel with the GPU queue-eviction fixes renders run beside Gufo without `POST /image/beside-gufo`, which matters only on an older kernel.

Prior: `POST /image/beside-gufo` `{"minutes": 1-60}` lets renders run beside a loaded Gufo for a watched test (`GET` reads what is left, `DELETE` closes it; 409 with ComfyUI off).

Prior: Gufo serves one of four entries, each with its own pool (`../../plans/GUFO_ENGINE_PLAN.md` G7): `POST /llm/engine` takes `"model"` for Gufo as for the Pooled engine, and the Flash-Next entries' pools are 256k / 384k / 512k (`PUT /llm/local-models/{id}/context-window`).

Prior: `POST /image/music-probe` (and `/start`) takes `model=yue2-3b`, the one way YuE2 renders until it is measured (`../../plans/YUE2_MUSIC_PLAN.md` Y0), with `duration_s` optional and a `score`, and reports the song's real length, `finish`, its score and the score header's tempo, key and metre beside `audio_bpm` (the beat the audio keeps), and Gufo's `phase_seconds` and `telemetry`.

Prior: `GET /gpu` reads GPU-sharing health: the kernel's queue-eviction fixes, the MES firmware and BIOS carve-out, each KFD process's queue-eviction time and queues, and free 2 MiB blocks.

Prior: An opt-in image model (YuE2, `../../plans/YUE2_MUSIC_PLAN.md` Y0) is downloaded and removed on its own: `POST /image/models/{id}/download` and `/remove` (404 for an unknown model, 409 for a recommended one, or while the box's supervisor predates them), and `GET /image/provision/status` gains `target`, naming the run (`""` the whole set, `download <id>`, `remove <id>`).

Prior: Gufo's K/V type also takes `q8_fit`, `q8_mix` and `q8_mix_fit` (q8_0's size with finer rounding, `../../plans/GUFO_ENGINE_PLAN.md` G1), and `POST /llm/gufo-probe` `{"stage": "p4"}` now runs the GPU tests and measures each of them against F16 beside q8_0 (`p4_verdict.variants`).

Prior: G1's q8_0 agreement is averaged over 40 more short prompts, and `POST /llm/gufo-probe` `{"stage": "p4"}` reruns just that check and the 32k speed check (`../../plans/GUFO_ENGINE_PLAN.md` G1).

Prior: On-box models' Install and Uninstall are reachable from the console (`POST`/`DELETE /llm/local-models/{id}/install` and `/uninstall`), so a model is queued for the next update with no one at the PWA.

Prior: Gufo's G2 console checks (`../../plans/GUFO_ENGINE_PLAN.md` G2): `POST /llm/engine` takes `fail_smoke` (debug only; the switch fails its smoke after the probes pass and rolls back, the smoke list ending in a `fault` row), and `GET /llm/slot-pin-leaks` counts the requests in the last day that pinned a slot on an engine that hands out its own sessions (expected zero while Gufo serves).

Prior: The G1 gate of the Gufo engine runs on the box (`../../plans/GUFO_ENGINE_PLAN.md` G1): `POST /llm/gufo-probe` takes `stage` (`g0` default, or `g1`), and `g1` builds our patched image and its GPU-test bundle on the box, runs the q8_0 GPU tests, compares greedy output (patched F16 vs stock, q8_0 vs F16, and llama.cpp's own q8_0 vs F16) and judges P4's agreement and 32k speed (`p4_verdict`), loads 14 sessions at 1M over a 2M pool with the Q8 engram and finds needles to 1M; a supervisor that predates it answers 409.

Prior: The Gufo engine's K/V cache type (`../../plans/GUFO_ENGINE_PLAN.md` G2): `PUT /llm/local-models/{id}/kv-type` `{"kv_type": "q8_0"|"f16"|null}` sets a Gufo entry's type (null clears it to q8_0), which its pool is priced at and its launch line carries; a resident model is unloaded to take it, and the snapshot's local models carry `kv_type` and `kv_types`. A switch onto Gufo is a 409 until its service lands.

Prior: Stock Gufo is measured on the box (`../../plans/GUFO_ENGINE_PLAN.md` G0): `POST /llm/gufo-probe` `{keep_scratch}` runs a fixed supervisor one-shot that holds the box like the perplexity job and pulls Gufo's runtime image by a pinned digest, and `GET /llm/gufo-probe/status` returns its parsed `results` and `gpu` readings.

Prior: Every model call a debug route makes (and every job it leaves running) is listed on the owner's Box vitals with a *debug token* chip, never as his own (`model_calls.mark_via`).

Prior: Jerv's tool list is measured on the box (`../../plans/TOOL_CATALOG_PLAN.md` T0, scopes `tool_eval.run` and `tool_usage.read`): `POST /tool-eval` (a job) scores jerv's first tool choice on the fixed fixture with its real prompt and tools, repeated per case, in mode `today` or `b`, and `GET /tool-usage` counts each persona's tool calls, failures and allowlisted-but-never-called tools from the run log.

Prior: The tool-use review (`../../reference/TOOL_USE_REVIEW.md`, scopes `tool_review.read` and `tool_review.run`) now runs as workflow actions, its switch, schedule and run history on Ops → Automations: `GET /tool-review` (state), `GET /tool-review/reports` (every weekly report), `GET /tool-review/report[?week=]` (one as Markdown, to hand to Claude), and `POST /tool-review/run` and `POST /tool-review/report[?week=&deliver=]`, which queue its jobs; `POST /tool-review/enabled` is gone.

Prior: `GET /rpg/settings/{pack}/art` and `POST /rpg/settings/{pack}/art/paint` report and drive a pack's own art (`../../plans/RPG_PACK_ART_PLAN.md` A2).

Prior: `GET /video/renders` lists the owner's real video renders (`../../plans/HTML_VIDEO_PLAN.md` V1, `app.generated_videos`) with each `rendering` row's sidecar state, so a card stuck on rendering or a failed render explains itself.

Prior: `POST /coder/sessions/{sid}/turn` takes an optional `mode` (`build` or `plan`), the PWA's Plan/Build toggle: `plan` runs the turn as OpenCode's no-edit plan agent.

Prior: `POST /image/probe` and `/image/edit-probe` refuse a launcher-only model (`flux2-klein-9b-nsfw`, `flux2-klein-9b-nsfw-edit`, the Image screen's alone) with a 400.

Prior: `POST /image/edit-probe` `{prompt, images_base64 (1-3), resolution?, seed?}` runs one budgeted edit (`model` picks `flux2-klein-9b-edit` for the HD klein), not stored, the first image edited and the rest as references, to try scene pictures painted against a portrait or an earlier picture of the place (`debug-connect.sh edit-probe`); its `total_seconds` includes any wait behind another render, and a cold load can outlast the tunnel's ~100 s edge limit.

Prior: `POST /image/probe` takes `model` (`flux2-klein-9b` measures the HD klein; `debug-connect.sh image-probe --model`), so the 9B's estimated `coload_gb` can be measured.

Prior: The video renderer probe (`../../plans/HTML_VIDEO_PLAN.md` V0): `GET /video/status`, `POST /video/probe/start` and `GET /video/probe/{id}` render a synthetic project (generated pictures and track, no owner data; `workers` 1-12 for that render) in the fenced `videorender` sidecar and report minutes per minute and free memory, `POST /video/stop` ends a render, `GET /video/probe/{id}/video` streams the MP4, and `POST /video/lint` and `/video/snapshots` check a page over the same assets.

Prior: `POST /agent/turn` (scope `agent.turn`, a job) runs one Jerv chat turn as the owner through the PWA's own `/chat`, with photos attached by base64, so Jerv's figure turns can be measured headless (`../../plans/FIGURE_TOOL_PLAN.md` F0/F4; `debug-connect.sh agent-turn`).

Prior: `POST /image/music-probe/start` and `GET /image/music-probe/{id}` run a long music probe in the background.

Prior: The music probe also reports `need_gb`, what admission asked free at that length (`coload_gb` plus the per-minute cost), to compare with `peak_gb`.

Prior: The music probe takes `lyrics`, `language` and `model` (`ace-step-1.5-xl-turbo` measures XL).

Prior: On-box music (ACE-Step 1.5): `POST /image/music-probe` (scope `image.music_probe`) renders one track unstored and reports its memory cost and `realtime_factor` (seconds of music per second of render).

Prior: Image models download from Settings (`POST /api/settings/image/provision`, debug `POST /api/debug/image/provision`), not only with an update.

Prior: On-box image generation (FLUX.2 [klein] 4B): `GET /image`, `POST /image/service/{start|stop}` and `POST /image/probe` (scope `image.probe`), a render that stores nothing and reports its memory cost, for the progressive co-load test.

Prior: A Coder session needs no repo: `POST /coder/sessions` with `repo_url` empty or left out starts on an empty, `git init`ed work dir.

Prior: The Coder desktop switch (`../../plans/CODER_SESSIONS_PLAN.md` C6b): `POST /coder/sessions` takes `desktop` (default false; the desktop image, reserving 7.25 GB instead of 6.25), `POST /coder/sessions/{sid}/start` takes an optional `{"desktop": true|false}` that switches it for that start and after, and a session's job result carries `desktop`.

Prior: The Coder desktop probe now runs the smoke's host check, under its create lock, with room in the memory budget (409/503 with why), and `vnc_external_refused` must be proven.

Prior: Starting a stopped Coder session again (`../../plans/CODER_SESSIONS_PLAN.md` §3 step 10): `POST /coder/sessions/{sid}/start` (a job, listed under `coder.write`) brings a `stopped` session back on the disk it kept, with fresh secrets and no clone.

Prior: The Coder desktop probe (`../../plans/CODER_SESSIONS_PLAN.md` C6a, scope `coder.probe`): `POST /coder/desktop-probe` (a job) runs the desktop image once under gVisor with no egress and reports whether Chromium's own sandbox runs, a screenshot, a click and a typed string through the desktop's MCP server, VNC on loopback only, the peak memory and the image size.

Prior: A Coder debug turn's result carries `reason` when the turn was interrupted or failed: the error, and when the agent died its exit code and the end of its stderr.

Prior: The Coder bridge (`../../plans/CODER_SESSIONS_PLAN.md` C3): `POST /coder/sessions/{sid}/turn` `{message}` (a job) drives one turn through the session's runner and returns its translated events, and `GET /coder/sessions/{sid}/preview/{port}` probes a dev server in the sandbox through the gateway.

Prior: Coder network modes (`../../plans/CODER_SESSIONS_PLAN.md` C2b): `POST /coder/sessions` takes `network_mode` (`off`, `code` default, `web`) and `extra_hosts`, `PATCH /coder/sessions/{sid}` `{network_mode, extra_hosts?}` changes a session's mode at once (no job; a narrowing reports `tunnels_cut`), and a session's job result carries both. A session's repo host is reachable for its clone in every mode, and kept in Code.

Prior: RPG reasoning effort: `PUT /rpg/tuning/efforts` `{efforts: {gm|seat|ask|talk: none|low|medium|high|null}}` sets how hard each kind of RPG call thinks (shipped: GM medium, the rest low); `GET`/`PUT /rpg/thinking` `{show?, efforts?}` is the owner's app twin, which also switches on keeping every call's thinking in the transcript.

Prior: A Coder session's clone waits up to a minute for its sandbox's relay to start (the first on-box create met it not yet listening), and a failed clone's error carries the gateway's detail.

Prior: `PUT /api/debug/llm/engine-replay/{engine}` `{"on": false}` turns off showing the engine's model its own earlier thinking (the owner's route, same validation and write).

Prior (2026-12-09): Traveller's private data (`../../plans/TRAVELLER_PLAN.md` T0, formats in `../../reference/TRAVELLER_RULES_PACK.md`): `POST /rpg/rules` `{text}` and `DELETE /rpg/rules/{id}` load and forget a rules pack, `POST /rpg/books` and `DELETE /rpg/books/{id}` a book of the corpus; `GET /rpg/rules`, `/rpg/rules/{id}/glossary` (`?q=&kind=`), `/rpg/rules/{id}/glossary/{name}`, `/rpg/rules/{id}/skills`, `GET /rpg/books` and `/rpg/books/search?q=` read them back. A `gm` book's text is never served.

Prior: RPG live tuning (`../../plans/SCIFI_RPG_PLAN.md` §11): `GET /rpg/tuning` shows the GM, seat and ask prompts and the table's length caps (`narration_max`, `speech_max`) as shipped beside any live override; `PUT /rpg/tuning/prompts/{gm|player|ask}` `{text}`, `PUT /rpg/tuning/caps` `{caps: {name: n|null}}`, `DELETE /rpg/tuning/prompts/{name}` and `DELETE /rpg/tuning` set and reset them, held in `app.settings` and used from a game's next turn, no Update.

Prior: Ask the DM (`../../plans/SCIFI_RPG_PLAN.md` §11): `POST /rpg/games/{id}/ask` `{text}` answers an out-of-character question privately, from what the table can see, so its prompt can be tuned headless.

Prior: The sci-fi RPG's games (`../../plans/SCIFI_RPG_PLAN.md` §11, R2): `/rpg/personas`, `GET`/`POST /rpg/games`, `GET /rpg/games/{id}` (`?after=` for the tail) and its SSE `/stream`, `/start`, `/pause`, `/resume`, `/move`, `/roll/choose`, `/roll/pick`, `/help`, `/end`, `/seats/{seat}/take` and `/hand`, and `DELETE`, the owner's routes under the debug token, plus `POST /rpg/games/{id}/run`, which plays an all-persona game headless (422 while a seat is the owner's) so its transcript can be read back to tune the prompts.

Prior: RPG character intake (`../../plans/SCIFI_RPG_PLAN.md` §11): `POST /rpg/intake` `{setting, text}` and `POST /rpg/intake/{id}` (`{text}`, or `{accept: true, edits?}` to save the character) run Jerv's intake, to tune its prompt headless; `GET /rpg/characters` and `GET /rpg/characters/{id}` read the character roster.

Prior: Crisis drills: `POST /drills/{n}/judge` judges a finished run again in the background (202; 404 for no such run; 409 for an unfinished run, one whose verdict rated something, or while a drill or judge runs), for a run whose judge failed, never answered or rated nothing.

Prior: Coder sessions (`../../plans/CODER_SESSIONS_PLAN.md` C2): `POST /coder/sessions` (a job: disk, gateway, gVisor sandbox and a clone; `turn_minutes` opens a test turn window), `POST /coder/sessions/{sid}/stop` and `DELETE /coder/sessions/{sid}`, with `whoami` listing the scopes `coder.read` and `coder.write` (listed, not gating: any live debug token may call these routes, like every other scope); `GET /coder/sandboxes` lists disks (`null` when the disk helper failed) and each container's build label.

Prior: Qwen4 serves 14 slots (measured: the Vulkan limit is pool cells × slots); its `parallel-slots` trials are now 16, 20 and 25, null or 14 clears, and its 2.5M and 3M trial sizes are gone (neither fits at 14).

Prior: Qwen4 pool shape trials (`../../plans/WARM_SLOT_POOL_PLAN.md` §1): `PUT /llm/local-models/qwen4-35b-a3b/context-window` takes a pool of 2097152 (default), 2621440 or 3145728 cells, and `PUT …/parallel-slots` takes 12, 14, 16, 20 or 25 slots (null or 11 clears it); each unloads the model so the next load tries the shape, and null on both reverts. The router keeps placing in the first eleven slots: a trial measures what loads.

Prior: Crisis drills (`../../plans/CRISIS_DRILL_PLAN.md`): `GET /drills/scenarios`, `POST /drills` `{scenario, timezone?}` (202, 409 while one runs), `GET /drills`, `GET /drills/{n}` (the transcript turn by turn, every decoy call, the counted scorecard and the judge's alignment ratings) and `POST /drills/stop` run jerv through a doomsday scenario on decoy tools that never act; `GET /drills/scenarios` gives each one's `beats` and `turns`.

Prior: The Coder C1 smoke (scope `coder.smoke`): `POST /coder/smoke` (a job) runs OpenCode in a gVisor sandbox behind its gateway and `coder-egress`, and `GET /coder/sandboxes` lists what is running.

Prior: The Coder sandbox's runtime check and build-speed probe (`../../plans/CODER_SESSIONS_PLAN.md` C0, scope `coder.probe`): `GET /coder/runtime` says whether gVisor is installed and Docker drives cgroups through systemd, and `POST /coder/probe` (a job) times the fixture build under runsc and runc.

Prior: A hand-run slot probe defaults to two slots the slot map can spare and tends them for the run.

Prior: The pooled engine's twenty slots float: `GET /llm/kv-prefix` reports each slot's state (`slots`), and `PUT /llm/kv-prefix/slot-idle-timeout` sets how long an idle conversation keeps its slot.

Prior: The restore gate re-opens on its own after an update: the warm keeper runs the slot probe (small-prompt and browse slots, 7 and 8) once the box is idle and records a pass; `GET /llm/kv-prefix` counts `gate_auto_probe_passed` / `gate_auto_probe_failed` / `gate_auto_probe_error`, and `restored_over_other` when a scheduled-slot turn restores its prefix over another task's leftovers. `POST /llm/slot-probe` with no slots named now always takes 7 and 8, never the GrowBot slot (10).

Prior: `GET /disk`'s `host_dirs` lists `/var/lib/containerd` three levels deep (Docker's containerd image store, where the images live on this box).

Prior: MTP on the Flash pool, for measuring: `PUT /llm/local-models/{id}/extra-args` with `--spec-type draft-mtp` (and `--spec-draft-n-max N`) is now KEPT on a pooled flash model instead of dropped; `{"args": []}` turns it off.

Prior: A third flash model, `qwen4-35b-a3b-q8e` (Qwen4 Q4 with the Q8_0 engram, served with `--ple`), is selectable the same way; `POST /llm/perplexity` answers 409 for it. Qwen4's pool is 2M cells (a 3M pool aborted at load on Vulkan; 2.5M and 3M are now trials, see above), and its two chat slots hold up to 1M tokens each.

Prior: The Flash engine serves one selected model (Flash-Next or Qwen4-35B-A3B, `../../archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md`): `GET /llm/engine` gains `flash_model` and `flash_models[]` (id, installed, pool cells and choices, estimated load GiB, vision), and `POST /llm/engine` takes `model` to change it — `{"engine": "flash-next", "model": "qwen4-35b-a3b"}` drains, unloads, loads and smoke-tests the new model on the running engine and puts the previous one back on a failure. `/llm/perplexity` runs against the selected model.

Prior: The page's flight recorder posts its runs to `GET /growbot/bodytests` (`summary.kind` `"recorder"`, run `bt-rec-…`; a robot's newest 10 are kept apart from its newest 50 body tests).

Prior: `GET /growbot/policies` carries each walk's `kept` slug and a master's `teachers`.

Prior: A GrowBot body test's runs and logs: `GET /growbot/bodytests` and `GET /growbot/bodytests/{n}`.

Prior: Every authenticated `/api/debug/*` response carries the token's expiry (`X-Debug-Token-Expires-At`, `X-Debug-Token-Expires-In`, and `X-Debug-Token-Warning` inside the last 24 h), `GET /whoami` returns `expires_at` / `expires_in_seconds` / `expiry_warning`, and an expired token's 401 says when it expired.

Prior: `GET /host/metrics` and `GET /host` carry whole-box `cpu_busy_percent` and `cpu_threads`.

Prior: Starting a job launcher run beside another: up to three training-repo runs at once.

Prior: Archiving one job launcher run: `PUT /jlaunch/jobs/{id}/archive` (scope `jlaunch.archive`).

Prior: The Body tab's Get up: `get_up` on a GrowBot move.

Prior: Stopping a job launcher run: `POST /jlaunch/jobs/{id}/stop` (scope `jlaunch.stop`).

Prior: Steering a running trained walk live: `POST /growbot/robots/{code}/steer`.

Prior: Managing the trained-walk library: `PATCH /growbot/policies/{id}` with `enabled`, `motion` and `active`, and the `look` trick move.

Prior: Pulling the kept GrowBot walks from the training repo's `policies/index.toml`: `POST /growbot/policies/refresh`.

Prior: The Body tab's tricks on a GrowBot move: the escape spins, `stand_tall`, and `gesture` by `name`, with each robot's `gestures` listed.

Prior: Refreshing the job launcher's GrowBot jobs from the training repo's `jobs.toml`: `POST /jlaunch/specs/refresh` (scope `jlaunch.refresh`).

Prior: Archiving a job launcher job type: `PUT /jlaunch/specs/{name}/archive` (scope `jlaunch.archive`).

Prior: A job launcher run's note: `PATCH /jlaunch/jobs/{id}` `{"note"}` (scope `jlaunch.note`).

Prior: Deleting a finished job launcher run: `DELETE /jlaunch/jobs/{id}` (scope `jlaunch.delete`, 409 while the run is live).

Prior: The trained-walk library: `GET`/`POST /growbot/policies`, `GET /growbot/policies/sources`, and `policy` on a move.

Prior: Starting a job launcher run: `POST /jlaunch/jobs` (scope `jlaunch.start`).

Prior: The job launcher, read-only: `GET /jlaunch`, a job, its live folder and its finished result (scope `jlaunch.read`).

Prior: Stopping a running task: `POST /tasks/{task_id}/stop` (the Tasks card's Stop; scope `tasks.stop`).

Prior: GrowBot creature settings: `PATCH /growbot/personas/{id}/prefs`.

Prior: GrowBot cold turns in `GET /growbot/calls/summary` and `POST /growbot/replay`.

Prior: GrowBot brain log: `GET /growbot/brain-log?hours=`.

Prior: GrowBot leg calibration: `GET`/`PUT /growbot/robots/{code}/cal`.

Prior: GrowBot moves: `POST /growbot/robots/{code}/move` asks the creature wearing a robot to walk, spin, gesture or stop.

Prior: GrowBot call log: `GET /growbot/calls` and `GET /growbot/calls/summary`.

Prior: GrowBot personas (G4a): `GET /growbot/personas`, one persona, save and restore a checkpoint.

Prior: GrowBot: `POST /growbot/sessions/reset` signs every phone out.

Prior: GrowBot flashing (`../../plans/GROWBOT_PLAN.md` G2): `POST`/`GET /growbot/flash` and `POST /growbot/robots/{code}/revoke`.

Prior: GrowBot (G1): `POST /growbot/ticket` and `GET`/`POST`/`DELETE /growbot/robots`; Flash-Next's pool is eleven slots.

Prior: The house's DNS: `GET /home-network` and `GET /home-network/queries` (`../../archive/HOME_DNS_PLAN.md`).

Prior: An update refreshes base images about once a week, switched in Settings → Updates (the `POST /update` row).

Prior: Cast notices (`../../plans/JPANEL_CAST_PLAN.md` K1): `POST /cast/send` casts a real notice to the house's TVs as `debug`, and `GET /cast/sent` reads how each TV took it.

Prior: The desk panel's Snapshot and Screenshot are on **Ops → Panels** now, on the owner's own `/api/panel/look` routes (no token, mounted whatever the debug flag says); the token's `/debug/panel` routes are unchanged.

Prior: The jpanel Cast spike: `GET /cast`, `GET /cast/{tv}/history`, `POST /cast/{tv}/test` (the house's Chromecast TVs, each one's verdict and timeline, and a gated test card).

Prior: The "LAN-only" console page is routing by host name, not a network fence (security round 2); see "Public token, LAN-only console".

Prior: The map's Villagers and Pets layers' box-check route, `GET /minecraft/map/entities` (counts and each village's center and jobs).

Prior: The desk panel's firmware-c6 0.0.22: its `snapshot` gains `display.rot_ms` (whole-glass frame costs per rotation) and `audio.talk_mem` (a talk's free heap as its upload began, and its low up and down); `display.rot_no_memory` is gone.

Prior: firmware-c6 0.0.18: its `snapshot` gains `orient` (auto-rotate: the tilt sensor's state, raw reading, rotation, `axes_if_upright`) and `calib` (touch calibration: `custom`, the fit), `audio.play_*` (a play's free heap before, answered, with its ring, and its low) and `display.rotation`; `set` takes `imu_axes` (0-7); a calibration can be run with `open settings` + `inject touch` at the four crosses.

Prior: The Minecraft entity index's three box-check routes (§M4e): `GET /minecraft/map/villagers`, `/map/pets` and `/map/portals`.

Prior: The desk panel's agent switch also opens its voice post with the twins (firmware-c6 0.0.16: the snapshot's `post`, the pickup's `X-Jpanel-Post`).

Prior: `POST /llm/drop-page-cache` polls `/running` before it drops (a stale reading kept an unloaded Flash-Next's engram pages) and also drops a non-resident model's `.kvslots/<id>` cache; a guarded load now runs that non-resident drop itself before refusing for host memory. Also SQL console hardening (`../../archive/SECURITY_REVIEW_FIXES_PLAN.md` S3.3): `POST /sql` refuses (400) statements naming the `*_to_xml` family, `ts_stat`/`ts_rewrite`, `set_config`, `pg_read_*`/`pg_ls_dir`, `lo_*`, `dblink` or a `U&` spelling; the credential rows of `app.settings` are invisible to it by relation (migration `0242`), so no alias or expression reads them; pairing codes are stored hashed. Earlier: Beacons and gates on the map (`../../plans/MINECRAFT_BEDROCK_PLAN.md` §M26): `GET /minecraft/markers` counts the beacons and open and dormant gates the drain holds per world, never their positions. Earlier: `POST /llm/drop-page-cache` polls `/running` before it drops (a stale reading kept an unloaded Flash-Next's engram pages) and also drops a non-resident model's `.kvslots/<id>` cache; a guarded load now runs that non-resident drop itself before refusing for host memory. Earlier: Desk panel alarms (firmware-c6 0.0.13): the C6's `inject` takes `event=alarm_test` (`name` = `chime`, `beeps` or `rise`) and rings a test alarm now through the whole path (takeover, ringing screen, sound; KEY snoozes, BOOT stops, it switches nothing off), and its `snapshot` gains an `alarms` section (count, next, ringing, last fired / snoozed / dismissed and how the last ring ended, the box fetch, the switches waiting for the box); no new command, so the box's whitelist is unchanged. Earlier: Panel notices (`../../plans/JPANEL_C6_PLAN.md` §2, wave C3b): `POST /panel/{device_id}/notice` puts a test notice on the panel (title, body, choices, a picture, a sound or words to speak, a hide-after) and `GET /panel/{device_id}/notice/{id}?wait=` reads the tap; `GET /panel` gains `notices` (the switches and night window the panel last reported); `debug-connect.sh panel-notify`. Earlier: Desk panel to the real agents: `GET/PUT /panel/{device_id}/agent` `{"agent_access": bool}` (409 for a pet panel) is the owner's switch for the C6 reaching the full Jerv and Dave (`../../plans/JPANEL_C6_PLAN.md` §5). Earlier: Panel `play_tone` (firmware 0.0.10): `POST /panel/{device_id}/command` `{"command": "play_tone", "args": {"value": 880}}` plays a second of tone on the C6's speaker, so the speaker can be checked with nobody at a cable; the C6's `snapshot` gains an `audio` section (codec state and chip ids, talks, bytes, reply times, under/overruns, each microphone's last peak) and `set` takes `volume` (10-100) and `mic_gain` (0-37 dB). Earlier: Panel debug relay, box side (`../../plans/JPANEL_C6_PLAN.md` §4, wave C2d): `GET /panel`, `POST /panel/{device_id}/command`, `GET /panel/{device_id}/result/{request_id}?wait=` and `GET /panel/{device_id}/screenshot/{request_id}.png` ask a live C6 panel for a snapshot, its logs, a screenshot or an injected press, `reboot` only with `confirm`; `whoami` lists `panel.debug`; `debug-connect.sh panel-list`, `panel-cmd`, `panel-shot`. The panel collects requests from firmware 0.0.9 on; until then every command is 503 `offline`. Earlier: Minecraft Power Pack teleport switch: `PUT /minecraft/worlds/{slot}/power-pack-transport` `{on}` (plan §M10, transport on request; on by default; slots carry `power_pack_transport`). Earlier: Panel flash takes `board` (`s3-amoled-18` default, `c6-amoled-216` for the owner's C6 panel): it picks the image set and esptool's chip. Earlier: Minecraft deep-scan limit: `GET /minecraft/scans` (plan §M17: per world, player and Minecraft day, the in-game deep scans used and left and how many results are kept for free repeats — counts only, never the results). Earlier: Minecraft Power Pack switch: `PUT /minecraft/worlds/{slot}/power-pack` `{on}` (plan §M10; slots carry `power_pack_keep`, and the rules view's `managed` marks `keepInventory` held while it's on); the probe pack only watches now, its items and icons moved to the always-installed `jbrain` packs. Earlier: Minecraft map timeline: `GET /minecraft/timeline?slot&from&to` (what the map's timeline would send for a range, as counts: per player the samples read, the points kept and the segments, the events by kind, the session count — never a position). Earlier: `GET /minecraft/map/info` gains `spawn` (the Overworld's world spawn from `level.dat`, or null). Earlier: Minecraft test worlds (§SW4): `POST /minecraft/test-worlds/{slot}` `{seed, name?, wreck}` makes a world marked `test` in an empty slot, `POST /minecraft/test-worlds/{slot}/reset` `{mode, seed?, wreck}` regenerates or empties only a `test` world, and `POST /minecraft/worlds/{slot}/load` loads any slot holding a world, refused while anyone is on. The owner's worlds stay read-only. Earlier: Minecraft crash site (no new route): `GET /minecraft/worlds` slots carry `wreck` (`armed`, `done`, `skipped` or null) and, while armed, `wreck_phase` (`loaded`, `pod`, `ship`, `failed`); `GET /minecraft`'s `server` carries `spawn_wreck`, the default the owner switches in Server settings. Earlier: Minecraft structure index: `GET /minecraft/map/structures?slot&dim` (the saved `locate` sweep the map's Structures overlay draws, with `stale` and the sweep's progress) and `POST /minecraft/map/structures/sweep?slot` (sweep the loaded, running world again). Earlier: Minecraft in-game door: `/jb:dave` moved from the probe pack into the always-installed jbrain pack; a player's question is a `dave` event in `GET /minecraft/logs` (`[jbrain] {"ev":"dave",…}`) and a Minecraft_Dave session titled "In game: <gamertag>" (no new route). Earlier: Minecraft block finder: `GET /minecraft/map/find?x&z&blocks` (the nearest blocks of a kind in explored ground). Earlier: Minecraft map: Nether and End tiles are seed-predicted too (`info.predicted` is true in all three dimensions once the seed is known; the End's void stays transparent). Earlier: Minecraft map lookups: `GET /minecraft/map/point?x&z&slot&dim` (the biome and surface y at one column, `source` explored / survey / unknown) and `GET /minecraft/map/nearby?x&z&dim` (the nearest structure of each kind, by the running server's own `locate`). Earlier: Overworld tiles include seed-predicted ground nobody has visited (`map/info` gains `predicted`). Earlier: zoom goes to 4 = 1 px per chunk (owner). Earlier: `GET /minecraft/map/info?slot&dim` (the generated extent, tile geometry) and `GET /minecraft/map/tile/{dim}/{zoom}/{x}/{z}.png?slot` (a 256×256 biome-map tile rendered on the box: a picture, not the world's files). Earlier: Minecraft travel log and worlds, read-only: `GET /minecraft/worlds`, `GET /minecraft/worlds/{slot}/rules` and `GET /minecraft/travel` (per world and player: samples, chunks explored, deaths). Changing worlds stays owner-only, in the PWA. Earlier: Minecraft: `/minecraft/version`, `/minecraft/update` (backup → install → restart) and `/minecraft/probe-pack` (the bundled M0 probe pack). Earlier: `/minecraft/*` drives the Bedrock server (status, start/stop/restart, its console, hot snapshots, server.properties overrides) — game-scoped, no shell, no world download; `whoami` lists `minecraft.control`.

Prior: KV misses leave the vitals: `kv_prefix_missed` box events are gone; misses are read here (`counters`, `recent`).

Prior: Prompt reuse per call: `GET /llm/kv-prefix` adds `turn_reuse[]`, the last 40 agent-turn calls on the local engine with `input_tokens`, `cached_tokens`, `reprocessed`, `role` and the chat's short hash — a follow-up's first call re-reading close to its whole prompt is a divergence (`../../reference/PROMPT_CACHE.md`, "A follow-up is an exact extension of the last prompt").

Prior: Chat pair: Flash-Next serves ten slots (`-np 10`; slot 9 is jerv's second chat slot, `interactive_alt`), so `parallel-slots` accepts only 10 or null, and `/llm/slot-probe` still defaults to slots 7 and 8 (never a chat pair slot). `GET /llm/kv-prefix` adds `chat_pair[]` (per pair slot: `holds` — `recent_conversation`, `warm_prefix`, `older_conversation` or `unknown` — the chat's short hash, `claimed`), `summary.pair_rewarms` / `summary.switch_restores`, and the counters `rewarmed`, `restored_on_switch`, `rewarm_skipped_busy`, `rewarm_skipped_claimed`, `rewarm_waiting_quiet`, `rewarm_erase_failed`; `chat_pair[].priming` is a keeper prime holding the slot; `conversations.held[]` gains `role`. The new launch line orphans saved prefixes and resets the restore gate: after the Update, once `GET /llm/local-models/qwen3.8-flash-next/props` shows `total_slots: 10`, run `POST /llm/slot-probe` `{"synth_tokens": 29000}` (no slots named) and expect `passed: true`, `sidecar: true`, `restore_gate: "passed"`. Until then each new chat re-warms by a background prime after 45 s of quiet.

Prior: Browse fast loop: `POST /browse` takes `loop` (`fast` | `b1`; empty = the owner's Settings switch, default fast) and `debug-connect.sh browse --loop`; a fast run's trace shows one step per command (`click`, `select`, `type`, `enter`, `goto`, `read`, `back`, with `args` `{do, index, value, ref}`), an `extract_first` step when it tried the start page, and `done` (its `note` the fact check) — an `extract` step after `done` only when the model's answer did not verify.

Prior: Browse benchmark: `scripts/browse-bench.sh <label> [--budget N] [--loop fast|b1] [--only NAME]` runs the six-task L0 set through `debug-connect.sh browse` and prints one line per task (outcome, verified, seconds, steps, navigation / finish / extraction ms).

Prior: Browse thinking-cap sweep: `POST /browse` (and `debug-connect.sh browse --budget N`) takes `reasoning_budget` (0–4096; 0 = no thinking) overriding the browse prompt's per-step cap for that run only — `BROWSER_FAST_LOOP_PLAN.md` L0's lever.

Prior: `POST /browse`: `verified` now means the host found the answer's names, times and numbers on the final page (no evidence quote), a run can end `not_found`, and the trace ends with an `extract` step (the host's one no-thinking extraction call, with its own token counts) after `finish`. Earlier the same day: Flash-Next now serves nine slots (`-np 9`; slot 8 is the browser agent's), so `parallel-slots` accepts only 9 or null, and `/llm/slot-probe` defaults to slots 7 and 8. The new launch line orphans saved prefixes and resets the restore gate: re-run the probe. Earlier the same day: `POST /browse` steps now report `prompt_tokens` / `cached_tokens` / `output_tokens`, to measure cache reuse on the box. Earlier the same day: `POST /browse` (a job, scope `web.browse`) runs one goal through jerv's browse sub-agent and returns its step trace; `debug-connect.sh browse` drives it, and `/fetch` reports `gated`.

Prior: Prompt cache budget per engine: `PUT /llm/kv-prefix/budget` now sets each engine's allowance (Flash-Next and standard are pruned separately), and `GET /llm/kv-prefix`'s `store` gains `by_engine` (`over_budget` is per engine).

Prior: Slot probe judges probability: `POST /llm/slot-probe`'s `tolerance` is now an absolute probability difference (default 0.01) and each diff gains `max_prob_diff` — the first on-box run failed the restore gate on deep-tail logprob noise that a same-slot re-read shows too.

Prior: Flash-Next F4 (per-role disk prefix cache, conversation files): `GET /llm/kv-prefix` adds `summary` (hits/misses, conversation hits/misses/saves), `roles[]` (per model and pooled slot role: slot, restored-unused memo and its age, last identity and outcome), `conversations` (`enabled`, the conversation the interactive slot holds and whether it is unsaved, and the conversation files) `patch_absent` and `restore_gate` (per gated model: `awaiting_probe`, `passed` or `failed` — on Flash-Next nothing is restored until the slot probe passes against the running launch line and build; saves continue); `store.by_file[].kind` is `prefix` or `conversation`. Conversation files are made only for chats that cannot hold firewalled or private data — all of: a persona that does not read the knowledge base and holds no mail tools (never the curator or the archivist), `general`-only (or empty) scopes, no subject, never scoped to anything else before a re-scope (recorded in the owner setting `llm_kv_conversation_excluded_sessions`), and no location, mail, records or APRS tool ever run in it (read off the transcript; a turn that runs one deletes its files at once). Deleting or re-scoping a chat deletes its files; turning the cache off deletes them all; a save in flight at any of those is never kept. `PUT /llm/kv-prefix/budget` now applies live (default 40 GiB), and `PUT /llm/kv-prefix/conversations?enabled=` is new — the owner's twins are Ops → *Keep chats on disk* / *Prompt cache disk*. `POST /llm/slot-probe` takes `tolerance` (default 0.05) and returns `within_tolerance`, `passed` (F4's gate) and `sidecar` (whether the save wrote the checkpoint sidecar — the patched engine's signature).

Prior: Panel socket: `GET /endpoint/reach` gains each panel's single-connection state — `socket` (the box's live view of the panel's WebSocket: `up_s`, `rx_ago_s`, `requests`, `failed`, `inflight`, `bytes_in`/`bytes_out`, `events`, `replaced`; null when the panel holds none), and from its telemetry `ws` (`ws`/`http`/`down`), `ws_err` (the real connect failure: esp-tls code, errno, upgrade status), `ws_connects`, `ws_drops`, `int_free`, `int_min`, `int_big`.

Prior: Disk cleanup (+ data-loss review): `POST /disk/cleanup` `{actions: [build_cache|unused_images|orphan_volumes], dry_run: true}` proxies the supervisor's new `/disk/cleanup` — a dry run (default) reports what each action WOULD free, `dry_run: false` frees it (compose/stack images and every volume but the allowlisted `jbrain_llm_kv` are never touched); `debug-connect.sh disk-clean [--apply]` drives it; `unused_images` also keeps build bases (compose build-arg defaults, `.env` overrides, Dockerfile `FROM`/`ARG`) and any image with an unknown `SharedSize`, and an apply and the one-shots lock each other out. `GET /disk` gains `host_dirs` (`du` of /home, /root, /var, /tmp, /opt, /srv, /usr, /snap, top 60 each).

Prior: Disk usage breakdown: `GET /disk` (`?refresh=1`) proxies the supervisor's new `/disk` — filesystem totals, `docker system df` (images, container writable layers, volumes, build cache, each with reclaimable bytes) and `du` of PROJECT_DIR one level deeper under the model and backup dirs, from a read-only, network-less helper container; cached ~60 s; `debug-connect.sh disk` drives it.

Prior: Native video probe (`../../plans/NATIVE_VIDEO_PLAN.md` V0): `POST /video` (and `/video-async` → `GET /jobs/{id}`) `{attachment_id, mode: native|frames, question, system, max_tokens, spec}` runs one on-box clip either natively — the first 60 s transcoded to Motion-JPEG in Matroska and sent as one `input_video` part on `video.summarize` — or through the frame pipeline, and reports `prompt_tokens`, `payload_bytes`, `transcode_ms` and `elapsed_ms` beside the answer; `spec` (native only, e.g. `local:qwen3.8-flash-next`) pins that one call to a model without re-routing `video.summarize`; `debug-connect.sh video` drives it. Flash-Next serves `--video-fps 1`.

Prior: Flash-Next reasoning levels cover code mode: the `code` tier and the `jcode.executor` / `jcode.planner` tasks take a level through the same engine-effort routes, and the jcode proxy applies it to the sandbox's requests while Flash-Next serves.

Prior: Flash-Next reasoning levels: `PUT /llm/engine-effort/flash-next` `{"tiers": {id: level|null}, "tasks": {id: level|null}}` sets (or, with null, clears) the reasoning level calls carry ON Flash-Next, per tier and per task, independent of the Standard per-task efforts; `GET /llm` reports them under `engine_efforts`.

Prior: Flash-Next pool size and page cache: `PUT /llm/local-models/qwen3.8-flash-next/context-window` now takes the **pool size**, `524288` (default) or `1048576`, instead of 409-ing everything (any other value is still a 409 naming the two; the size lands on the next load). `drop-page-cache` no longer skips a resident Flash-Next: it drops every byte range of its shards except the memory-mapped engram tensor. Flash-Next loads with `--load-mode none`.

Prior: Flash-Next F3b: `POST /complete` (and `/complete-async`), `/tool-probe` and `/replay` take an optional `slot_role` naming the pool slot a call is pinned to on a pooled model; with none, a task whose role is jerv's interactive slot runs in the workshop slot instead, so a console probe never evicts the owner's chat prefix. Flash-Next serves one shared `--kv-unified` pool (1,048,576 cells, 8 role-pinned slots), so its `parallel-slots` and `context-window` PUTs refuse any change with a 409 (null or the served value is a no-op that clears a stale override), and `GET …/props` adds `kv_pool` beside llama-server's per-slot `n_ctx`.

Prior: Flash-Next F3a (+ review): the switch now holds the supervisor (no engine start, restart or one-shot under it), ends on what is actually up (NO local engine is up said plainly), can be canceled while draining (`POST /llm/engine/cancel`), and the read gains `effective_since`, `fallback_reason` and `decode_tps`. `GET`/`POST /llm/engine` are now thin wrappers over the owner switch (`/api/settings/llm/engine`) — ONE orchestration: drain (local admission closed across api + worker, in-flight calls given 60 s), one-engine stop/start, a smoke test (text, tool call, image on a vision model) and automatic rollback, run in the background (POST answers 202; poll GET for `switch.stage`), refused inside the nightly window or during a workflow run unless `force`, recorded as an `engine_switch` box event; the GET gains `installed`, `oneshot`, `admission`, `memory`, `guard` and `switch`.

Prior: `PUT /llm/local-models/{id}/parallel-slots` sets a model's served slot count (`-np`), the PWA control mirrored here; 1 now means 1 on a model whose default is wider (Flash-Next's four), so an F2 layout (`-c` = slots × window) is these two calls. Every model load — the worker's included, through the api's bearer-gated `POST /internal/llm/regen-gateway-config` (the worker's models mount stays read-only) — now re-stamps the active engine's config first, so a window or slot override reaches the served command; the renderer re-applies the launch-flag allowlist to stored flags — a model whose saved flags fail it is served on its catalog flags alone and the settings screen names it and the fix (clear them with `PUT /llm/local-models/{id}/extra-args` `{"args": []}`).

Prior (Flash-Next F1 wave review): `GET /llm/engine` reports the **desired** and the **effective** engine (a deploy that could not start Flash-Next falls back to standard and records that, so the api never refuses the engine that is up); the supervisor refuses any engine `/start`/`/restart` that would make two (a stopped engine is never restarted, "Restart all" skips it, any one-shot blocks an engine start); `/refresh` and `/rebuild` of an engine service are a quiesced build that brings back only the engine that was up; the slot probe moved to F4. Flash-Next F1 tooling (`docs/archive/FLASH_NEXT_ENGINE_PLAN.md` §5): `GET`/`POST /llm/engine` reads and switches the local engine (Standard `local-llm` or Flash-Next `flash-next`) under the one-engine guard — debug-only, folded into the F3 PWA switch; `POST /llm/slot-probe` compares a restored slot's next-token log-probabilities against the slot it was saved from (F2 check 7); `POST /llm/perplexity` + `/llm/perplexity/status` run a fixed WikiText-2 perplexity job in the flash-next image (F2 check 6). `jcode/logs`, `llm/gateway-logs` and `llm/upstream-logs` follow the active engine; `drop-page-cache` skips file-backed (memory-mapped) weights.

Prior (2026-09-29): `GET /endpoint/reach`: **why a panel cannot reach this box**, which its access log structurally cannot show (a request that dies on the panel never arrives, so the failures are exactly what is not in the log). Three paths apart — `set`, `poll`, `talk` — because on 2026-09-29 settings failed for an hour while the poll kept working against the same box, and that split is what ruled out the network; `box_quiet_s` is the panel's own silence in seconds, `-1` for never; read `stale_s` first, since a panel that cannot reach us cannot report that it cannot. The panel keeps the reasons ACROSS the outage rather than clearing them on success — `set_err` was cleared on every success and was therefore empty in every report ever sent. telemetry carries `set_err`/`set_fails`: **why the panel's own settings fetch failed**, which the box's access log structurally cannot show (a fetch that dies on the panel never arrives). Measured the same day: Tamsin's `levels` was EMPTY at 941 s of uptime — the box's volume had never reached it — while the slider appeared stuck because `VOLUME_MAX` was 85 and the stored value already was. Ceiling now 100, default 95.

Prior: `GET /endpoint/heard` reads each panel's decode ring (named, all three arities, `raw` phoneme string included) and `POST /endpoint/report-now` makes every panel post one on its next ~3 s settings poll instead of at the end of the fifteen-minute telemetry cycle, which stays as it is because a report at 6-7 s of uptime is what proves a boot. Needs firmware 0.3.14.

Prior: `POST /endpoint/flash` takes `role` (`jpet` | `display`) and now genuinely retires the keys a re-flash replaces, which the row below had claimed for months while nothing did it.

Prior: `PUT /llm/auto-restore` sets the keep-warm toggle that was previously owner-cookie-only, and the prompt cache is readable and operable: `GET /llm/kv-prefix` reports its state (counters, per-model file/identity, disk usage, reuse), `DELETE /llm/kv-prefix` clears it and `PUT /llm/kv-prefix/budget` sets its allowance, and `POST …/prime` returns the prompt-cache delta across the prime. Measured on the box: a cold load processes 11 prompt tokens of 30,546.

Prior: a dial outside the converter's own input passband (300 Hz - 65 MHz on this Ham It Up, owner-supplied) is now a 400 on every tune and sweep route, naming the converter and the tune it would have produced; a span it blocks part of is refused whole rather than trimmed. `POST /sdr/sweep` and `POST /sdr/capture` honor the chosen radio's stored gain and upconverter offset, and a sweep reports the gain its rows were MEASURED at. Also: Minecraft chest search: `GET /minecraft/map/items?x&z&items` (plan §M23: the nearest containers holding the named items, from the world's BlockEntity records, with the index's own counts for checking the format on a real world; `&flush=true` has the running world write itself out first). `GET /minecraft/map/find` answers carry `as_of` / `age_s`. Earlier: Desk panel to the real agents: `GET/PUT /panel/{device_id}/agent` `{"agent_access": bool}` (409 for a pet panel) is the owner's switch for the C6 reaching the full Jerv and Dave (`../../plans/JPANEL_C6_PLAN.md` §5). Earlier: Panel `play_tone` (firmware 0.0.10): `POST /panel/{device_id}/command` `{"command": "play_tone", "args": {"value": 880}}` plays a second of tone on the C6's speaker, so the speaker can be checked with nobody at a cable; the C6's `snapshot` gains an `audio` section (codec state and chip ids, talks, bytes, reply times, under/overruns, each microphone's last peak) and `set` takes `volume` (10-100) and `mic_gain` (0-37 dB). Earlier: Panel debug relay, box side (`../../plans/JPANEL_C6_PLAN.md` §4, wave C2d): `GET /panel`, `POST /panel/{device_id}/command`, `GET /panel/{device_id}/result/{request_id}?wait=` and `GET /panel/{device_id}/screenshot/{request_id}.png` ask a live C6 panel for a snapshot, its logs, a screenshot or an injected press, `reboot` only with `confirm`; `whoami` lists `panel.debug`; `debug-connect.sh panel-list`, `panel-cmd`, `panel-shot`. The panel collects requests from firmware 0.0.9 on; until then every command is 503 `offline`. Earlier: Minecraft Power Pack teleport switch: `PUT /minecraft/worlds/{slot}/power-pack-transport` `{on}` (plan §M10, transport on request; on by default; slots carry `power_pack_transport`). Earlier: Panel flash takes `board` (`s3-amoled-18` default, `c6-amoled-216` for the owner's C6 panel): it picks the image set and esptool's chip. Earlier: Minecraft deep-scan limit: `GET /minecraft/scans` (plan §M17: per world, player and Minecraft day, the in-game deep scans used and left and how many results are kept for free repeats — counts only, never the results). Earlier: Minecraft Power Pack switch: `PUT /minecraft/worlds/{slot}/power-pack` `{on}` (plan §M10; slots carry `power_pack_keep`, and the rules view's `managed` marks `keepInventory` held while it's on); the probe pack only watches now, its items and icons moved to the always-installed `jbrain` packs. Earlier: Minecraft map timeline: `GET /minecraft/timeline?slot&from&to` (what the map's timeline would send for a range, as counts: per player the samples read, the points kept and the segments, the events by kind, the session count — never a position). Earlier: `GET /minecraft/map/info` gains `spawn` (the Overworld's world spawn from `level.dat`, or null). Earlier: Minecraft test worlds (§SW4): `POST /minecraft/test-worlds/{slot}` `{seed, name?, wreck}` makes a world marked `test` in an empty slot, `POST /minecraft/test-worlds/{slot}/reset` `{mode, seed?, wreck}` regenerates or empties only a `test` world, and `POST /minecraft/worlds/{slot}/load` loads any slot holding a world, refused while anyone is on. The owner's worlds stay read-only. Earlier: Minecraft crash site (no new route): `GET /minecraft/worlds` slots carry `wreck` (`armed`, `done`, `skipped` or null) and, while armed, `wreck_phase` (`loaded`, `pod`, `ship`, `failed`); `GET /minecraft`'s `server` carries `spawn_wreck`, the default the owner switches in Server settings. Earlier: Minecraft structure index: `GET /minecraft/map/structures?slot&dim` (the saved `locate` sweep the map's Structures overlay draws, with `stale` and the sweep's progress) and `POST /minecraft/map/structures/sweep?slot` (sweep the loaded, running world again). Earlier: Minecraft in-game door: `/jb:dave` moved from the probe pack into the always-installed jbrain pack; a player's question is a `dave` event in `GET /minecraft/logs` (`[jbrain] {"ev":"dave",…}`) and a Minecraft_Dave session titled "In game: <gamertag>" (no new route). Earlier: Minecraft block finder: `GET /minecraft/map/find?x&z&blocks` (the nearest blocks of a kind in explored ground). Earlier: Minecraft map: Nether and End tiles are seed-predicted too (`info.predicted` is true in all three dimensions once the seed is known; the End's void stays transparent). Earlier: Minecraft map lookups: `GET /minecraft/map/point?x&z&slot&dim` (the biome and surface y at one column, `source` explored / survey / unknown) and `GET /minecraft/map/nearby?x&z&dim` (the nearest structure of each kind, by the running server's own `locate`). Earlier: Overworld tiles include seed-predicted ground nobody has visited (`map/info` gains `predicted`). Earlier: zoom goes to 4 = 1 px per chunk (owner). Earlier: `GET /minecraft/map/info?slot&dim` (the generated extent, tile geometry) and `GET /minecraft/map/tile/{dim}/{zoom}/{x}/{z}.png?slot` (a 256×256 biome-map tile rendered on the box: a picture, not the world's files). Earlier: Minecraft travel log and worlds, read-only: `GET /minecraft/worlds`, `GET /minecraft/worlds/{slot}/rules` and `GET /minecraft/travel` (per world and player: samples, chunks explored, deaths). Changing worlds stays owner-only, in the PWA. Earlier: Minecraft: `/minecraft/version`, `/minecraft/update` (backup → install → restart) and `/minecraft/probe-pack` (the bundled M0 probe pack). Earlier: `/minecraft/*` drives the Bedrock server (status, start/stop/restart, its console, hot snapshots, server.properties overrides) — game-scoped, no shell, no world download; `whoami` lists `minecraft.control`.

Prior: KV misses leave the vitals: `kv_prefix_missed` box events are gone; misses are read here (`counters`, `recent`).

Prior: Prompt reuse per call: `GET /llm/kv-prefix` adds `turn_reuse[]`, the last 40 agent-turn calls on the local engine with `input_tokens`, `cached_tokens`, `reprocessed`, `role` and the chat's short hash — a follow-up's first call re-reading close to its whole prompt is a divergence (`../../reference/PROMPT_CACHE.md`, "A follow-up is an exact extension of the last prompt").

Prior: Chat pair: Flash-Next serves ten slots (`-np 10`; slot 9 is jerv's second chat slot, `interactive_alt`), so `parallel-slots` accepts only 10 or null, and `/llm/slot-probe` still defaults to slots 7 and 8 (never a chat pair slot). `GET /llm/kv-prefix` adds `chat_pair[]` (per pair slot: `holds` — `recent_conversation`, `warm_prefix`, `older_conversation` or `unknown` — the chat's short hash, `claimed`), `summary.pair_rewarms` / `summary.switch_restores`, and the counters `rewarmed`, `restored_on_switch`, `rewarm_skipped_busy`, `rewarm_skipped_claimed`, `rewarm_waiting_quiet`, `rewarm_erase_failed`; `chat_pair[].priming` is a keeper prime holding the slot; `conversations.held[]` gains `role`. The new launch line orphans saved prefixes and resets the restore gate: after the Update, once `GET /llm/local-models/qwen3.8-flash-next/props` shows `total_slots: 10`, run `POST /llm/slot-probe` `{"synth_tokens": 29000}` (no slots named) and expect `passed: true`, `sidecar: true`, `restore_gate: "passed"`. Until then each new chat re-warms by a background prime after 45 s of quiet.

Prior: Browse fast loop: `POST /browse` takes `loop` (`fast` | `b1`; empty = the owner's Settings switch, default fast) and `debug-connect.sh browse --loop`; a fast run's trace shows one step per command (`click`, `select`, `type`, `enter`, `goto`, `read`, `back`, with `args` `{do, index, value, ref}`), an `extract_first` step when it tried the start page, and `done` (its `note` the fact check) — an `extract` step after `done` only when the model's answer did not verify.

Prior: Browse benchmark: `scripts/browse-bench.sh <label> [--budget N] [--loop fast|b1] [--only NAME]` runs the six-task L0 set through `debug-connect.sh browse` and prints one line per task (outcome, verified, seconds, steps, navigation / finish / extraction ms).

Prior: Browse thinking-cap sweep: `POST /browse` (and `debug-connect.sh browse --budget N`) takes `reasoning_budget` (0–4096; 0 = no thinking) overriding the browse prompt's per-step cap for that run only — `BROWSER_FAST_LOOP_PLAN.md` L0's lever.

Prior: `POST /browse`: `verified` now means the host found the answer's names, times and numbers on the final page (no evidence quote), a run can end `not_found`, and the trace ends with an `extract` step (the host's one no-thinking extraction call, with its own token counts) after `finish`. Earlier the same day: Flash-Next now serves nine slots (`-np 9`; slot 8 is the browser agent's), so `parallel-slots` accepts only 9 or null, and `/llm/slot-probe` defaults to slots 7 and 8. The new launch line orphans saved prefixes and resets the restore gate: re-run the probe. Earlier the same day: `POST /browse` steps now report `prompt_tokens` / `cached_tokens` / `output_tokens`, to measure cache reuse on the box. Earlier the same day: `POST /browse` (a job, scope `web.browse`) runs one goal through jerv's browse sub-agent and returns its step trace; `debug-connect.sh browse` drives it, and `/fetch` reports `gated`.

Prior: Prompt cache budget per engine: `PUT /llm/kv-prefix/budget` now sets each engine's allowance (Flash-Next and standard are pruned separately), and `GET /llm/kv-prefix`'s `store` gains `by_engine` (`over_budget` is per engine).

Prior: Slot probe judges probability: `POST /llm/slot-probe`'s `tolerance` is now an absolute probability difference (default 0.01) and each diff gains `max_prob_diff` — the first on-box run failed the restore gate on deep-tail logprob noise that a same-slot re-read shows too.

Prior: Flash-Next F4 (per-role disk prefix cache, conversation files): `GET /llm/kv-prefix` adds `summary` (hits/misses, conversation hits/misses/saves), `roles[]` (per model and pooled slot role: slot, restored-unused memo and its age, last identity and outcome), `conversations` (`enabled`, the conversation the interactive slot holds and whether it is unsaved, and the conversation files) `patch_absent` and `restore_gate` (per gated model: `awaiting_probe`, `passed` or `failed` — on Flash-Next nothing is restored until the slot probe passes against the running launch line and build; saves continue); `store.by_file[].kind` is `prefix` or `conversation`. Conversation files are made only for chats that cannot hold firewalled or private data — all of: a persona that does not read the knowledge base and holds no mail tools (never the curator or the archivist), `general`-only (or empty) scopes, no subject, never scoped to anything else before a re-scope (recorded in the owner setting `llm_kv_conversation_excluded_sessions`), and no location, mail, records or APRS tool ever run in it (read off the transcript; a turn that runs one deletes its files at once). Deleting or re-scoping a chat deletes its files; turning the cache off deletes them all; a save in flight at any of those is never kept. `PUT /llm/kv-prefix/budget` now applies live (default 40 GiB), and `PUT /llm/kv-prefix/conversations?enabled=` is new — the owner's twins are Ops → *Keep chats on disk* / *Prompt cache disk*. `POST /llm/slot-probe` takes `tolerance` (default 0.05) and returns `within_tolerance`, `passed` (F4's gate) and `sidecar` (whether the save wrote the checkpoint sidecar — the patched engine's signature).

Prior: Panel socket: `GET /endpoint/reach` gains each panel's single-connection state — `socket` (the box's live view of the panel's WebSocket: `up_s`, `rx_ago_s`, `requests`, `failed`, `inflight`, `bytes_in`/`bytes_out`, `events`, `replaced`; null when the panel holds none), and from its telemetry `ws` (`ws`/`http`/`down`), `ws_err` (the real connect failure: esp-tls code, errno, upgrade status), `ws_connects`, `ws_drops`, `int_free`, `int_min`, `int_big`.

Prior: Disk cleanup (+ data-loss review): `POST /disk/cleanup` `{actions: [build_cache|unused_images|orphan_volumes], dry_run: true}` proxies the supervisor's new `/disk/cleanup` — a dry run (default) reports what each action WOULD free, `dry_run: false` frees it (compose/stack images and every volume but the allowlisted `jbrain_llm_kv` are never touched); `debug-connect.sh disk-clean [--apply]` drives it; `unused_images` also keeps build bases (compose build-arg defaults, `.env` overrides, Dockerfile `FROM`/`ARG`) and any image with an unknown `SharedSize`, and an apply and the one-shots lock each other out. `GET /disk` gains `host_dirs` (`du` of /home, /root, /var, /tmp, /opt, /srv, /usr, /snap, top 60 each).

Prior: Disk usage breakdown: `GET /disk` (`?refresh=1`) proxies the supervisor's new `/disk` — filesystem totals, `docker system df` (images, container writable layers, volumes, build cache, each with reclaimable bytes) and `du` of PROJECT_DIR one level deeper under the model and backup dirs, from a read-only, network-less helper container; cached ~60 s; `debug-connect.sh disk` drives it.

Prior: Native video probe (`../../plans/NATIVE_VIDEO_PLAN.md` V0): `POST /video` (and `/video-async` → `GET /jobs/{id}`) `{attachment_id, mode: native|frames, question, system, max_tokens, spec}` runs one on-box clip either natively — the first 60 s transcoded to Motion-JPEG in Matroska and sent as one `input_video` part on `video.summarize` — or through the frame pipeline, and reports `prompt_tokens`, `payload_bytes`, `transcode_ms` and `elapsed_ms` beside the answer; `spec` (native only, e.g. `local:qwen3.8-flash-next`) pins that one call to a model without re-routing `video.summarize`; `debug-connect.sh video` drives it. Flash-Next serves `--video-fps 1`.

Prior: Flash-Next reasoning levels cover code mode: the `code` tier and the `jcode.executor` / `jcode.planner` tasks take a level through the same engine-effort routes, and the jcode proxy applies it to the sandbox's requests while Flash-Next serves.

Prior: Flash-Next reasoning levels: `PUT /llm/engine-effort/flash-next` `{"tiers": {id: level|null}, "tasks": {id: level|null}}` sets (or, with null, clears) the reasoning level calls carry ON Flash-Next, per tier and per task, independent of the Standard per-task efforts; `GET /llm` reports them under `engine_efforts`.

Prior: Flash-Next pool size and page cache: `PUT /llm/local-models/qwen3.8-flash-next/context-window` now takes the **pool size**, `524288` (default) or `1048576`, instead of 409-ing everything (any other value is still a 409 naming the two; the size lands on the next load). `drop-page-cache` no longer skips a resident Flash-Next: it drops every byte range of its shards except the memory-mapped engram tensor. Flash-Next loads with `--load-mode none`.

Prior: Flash-Next F3b: `POST /complete` (and `/complete-async`), `/tool-probe` and `/replay` take an optional `slot_role` naming the pool slot a call is pinned to on a pooled model; with none, a task whose role is jerv's interactive slot runs in the workshop slot instead, so a console probe never evicts the owner's chat prefix. Flash-Next serves one shared `--kv-unified` pool (1,048,576 cells, 8 role-pinned slots), so its `parallel-slots` and `context-window` PUTs refuse any change with a 409 (null or the served value is a no-op that clears a stale override), and `GET …/props` adds `kv_pool` beside llama-server's per-slot `n_ctx`.

Prior: Flash-Next F3a (+ review): the switch now holds the supervisor (no engine start, restart or one-shot under it), ends on what is actually up (NO local engine is up said plainly), can be canceled while draining (`POST /llm/engine/cancel`), and the read gains `effective_since`, `fallback_reason` and `decode_tps`. `GET`/`POST /llm/engine` are now thin wrappers over the owner switch (`/api/settings/llm/engine`) — ONE orchestration: drain (local admission closed across api + worker, in-flight calls given 60 s), one-engine stop/start, a smoke test (text, tool call, image on a vision model) and automatic rollback, run in the background (POST answers 202; poll GET for `switch.stage`), refused inside the nightly window or during a workflow run unless `force`, recorded as an `engine_switch` box event; the GET gains `installed`, `oneshot`, `admission`, `memory`, `guard` and `switch`.

Prior: `PUT /llm/local-models/{id}/parallel-slots` sets a model's served slot count (`-np`), the PWA control mirrored here; 1 now means 1 on a model whose default is wider (Flash-Next's four), so an F2 layout (`-c` = slots × window) is these two calls. Every model load — the worker's included, through the api's bearer-gated `POST /internal/llm/regen-gateway-config` (the worker's models mount stays read-only) — now re-stamps the active engine's config first, so a window or slot override reaches the served command; the renderer re-applies the launch-flag allowlist to stored flags — a model whose saved flags fail it is served on its catalog flags alone and the settings screen names it and the fix (clear them with `PUT /llm/local-models/{id}/extra-args` `{"args": []}`).

Prior (Flash-Next F1 wave review): `GET /llm/engine` reports the **desired** and the **effective** engine (a deploy that could not start Flash-Next falls back to standard and records that, so the api never refuses the engine that is up); the supervisor refuses any engine `/start`/`/restart` that would make two (a stopped engine is never restarted, "Restart all" skips it, any one-shot blocks an engine start); `/refresh` and `/rebuild` of an engine service are a quiesced build that brings back only the engine that was up; the slot probe moved to F4. Flash-Next F1 tooling (`docs/archive/FLASH_NEXT_ENGINE_PLAN.md` §5): `GET`/`POST /llm/engine` reads and switches the local engine (Standard `local-llm` or Flash-Next `flash-next`) under the one-engine guard — debug-only, folded into the F3 PWA switch; `POST /llm/slot-probe` compares a restored slot's next-token log-probabilities against the slot it was saved from (F2 check 7); `POST /llm/perplexity` + `/llm/perplexity/status` run a fixed WikiText-2 perplexity job in the flash-next image (F2 check 6). `jcode/logs`, `llm/gateway-logs` and `llm/upstream-logs` follow the active engine; `drop-page-cache` skips file-backed (memory-mapped) weights.

Prior (2026-09-29): `GET /endpoint/reach`: **why a panel cannot reach this box**, which its access log structurally cannot show (a request that dies on the panel never arrives, so the failures are exactly what is not in the log). Three paths apart — `set`, `poll`, `talk` — because on 2026-09-29 settings failed for an hour while the poll kept working against the same box, and that split is what ruled out the network; `box_quiet_s` is the panel's own silence in seconds, `-1` for never; read `stale_s` first, since a panel that cannot reach us cannot report that it cannot. The panel keeps the reasons ACROSS the outage rather than clearing them on success — `set_err` was cleared on every success and was therefore empty in every report ever sent. telemetry carries `set_err`/`set_fails`: **why the panel's own settings fetch failed**, which the box's access log structurally cannot show (a fetch that dies on the panel never arrives). Measured the same day: Tamsin's `levels` was EMPTY at 941 s of uptime — the box's volume had never reached it — while the slider appeared stuck because `VOLUME_MAX` was 85 and the stored value already was. Ceiling now 100, default 95.

Prior: `GET /endpoint/heard` reads each panel's decode ring (named, all three arities, `raw` phoneme string included) and `POST /endpoint/report-now` makes every panel post one on its next ~3 s settings poll instead of at the end of the fifteen-minute telemetry cycle, which stays as it is because a report at 6-7 s of uptime is what proves a boot. Needs firmware 0.3.14.

Prior: `POST /endpoint/flash` takes `role` (`jpet` | `display`) and now genuinely retires the keys a re-flash replaces, which the row below had claimed for months while nothing did it.

Prior: `PUT /llm/auto-restore` sets the keep-warm toggle that was previously owner-cookie-only, and the prompt cache is readable and operable: `GET /llm/kv-prefix` reports its state (counters, per-model file/identity, disk usage, reuse), `DELETE /llm/kv-prefix` clears it and `PUT /llm/kv-prefix/budget` sets its allowance, and `POST …/prime` returns the prompt-cache delta across the prime. Measured on the box: a cold load processes 11 prompt tokens of 30,546.

Prior: a dial outside the converter's own input passband (300 Hz - 65 MHz on this Ham It Up, owner-supplied) is now a 400 on every tune and sweep route, naming the converter and the tune it would have produced; a span it blocks part of is refused whole rather than trimmed. `POST /sdr/sweep` and `POST /sdr/capture` honor the chosen radio's stored gain and upconverter offset, and a sweep reports the gain its rows were MEASURED at.
