# Music generation: one-off tracks and looping RPG soundtracks, on the box

> **Status:** Scheduled · **Last verified:** 2026-12-13 · **Waves:** M0◻️ M1◻️ M2◻️ M3◻️ M4◻️ M5◻️ M6◻️ M7◻️

The owner wants music made on the box (2026-12-13): instrumental, ambient, video-game style
background music for the Traveller and sci-fi RPG tables. It should loop and change with the
scene's intensity (calm, tension, combat). The music is pre-generated, not made live at the
table. Jerv also gets tools to make one-off tracks from chat, as well as the loops. No lyrics,
no vocals. This plan runs it the same way pictures run: ComfyUI on the box, the shared render
core's memory rules, the BlobStore, and a background task that marks each piece ready or
failed.

## 1. Model choice

Research of 2026-12-13 (sources in §9). Of the open models, two fit:

| | ACE-Step 1.5 (Feb 2026), 1.5 XL (Apr 2026) | Stable Audio 3 Small / Medium (May 2026) |
|---|---|---|
| License | MIT, commercial output allowed | Stability Community License: free under $1M a year in revenue. HF-gated, plus Gemma terms for its text encoder |
| Size | under 4 GB with the LM planner off. XL: 4B decoder, 12 GB minimum, 20 GB recommended | Small 0.5B. Medium 2B, peaks around 6.5 GB |
| Length | 10 s to 10 min | Small up to 120 s, Medium up to about 380 s |
| Controls | BPM, key/scale, time signature and duration as metadata, plus tags | text prompt only (BPM written in the prompt) |
| Editing | repaint (regenerate a time range), extend, cover (restyle keeping the structure), lego (add a track over an existing one), extract (stems). Lego and extract are base-model only | inpainting and continuation |
| ComfyUI | native text-to-music. Native docs still say repaint and cover are not supported. The community `ComfyUI-AceMusic` pack claims them all | official workflow, may need a nightly |
| Fit | **primary** | second, for drones and textured ambient |

**Decision:** ACE-Step 1.5 is the model. Its BPM and key controls and its repaint and lego modes
are what loops and intensity layers need. Stable Audio 3 is a later add (M7), only after a
spike shows it runs on this box: Medium asks for Flash Attention 2, which is not a given on ROCm
gfx1151. MusicGen (2023, non-commercial) and the song models (YuE, LeVo, DiffRhythm) are out.
Magenta RealTime 2 (live, steerable streaming) is noted for a possible live mode, not planned.

## 2. Constraints carried over

- **A render never evicts the LLM** (`image_gen/render.py`). Music uses the same co-load budget,
  floor watchdog and keep-warm timer. The catalog entry is sized to fit beside Qwen4 with klein
  either freed or fitting too. A klein model ComfyUI holds warm may be freed to make room. The
  LLM may not. Whether XL fits is an M0 measurement, not an assumption.
- **No terminal** (CLAUDE.md #10). Install, update and uninstall go through the PWA, the same way
  as "Download image model": a catalog entry, the supervisor's provision one-shot, On-box models.
  A ComfyUI image bump or custom node pack ships through Ops → Update.
- **Rules 1 to 3.** No LLM call in the render path. Bytes go through the BlobStore. Every new table
  is owner-only under RLS, with its isolation test.
- **Licenses** are recorded in the catalog entry, like klein's Apache-2.0 note.

## 3. What gets built

- **Catalog and workflows.** `image_gen` grows a sibling, `music_gen/` (or the render core gets a
  media kind; M1 decides). It has a catalog entry for ACE-Step 1.5 turbo (and base for lego and
  extract), workflow templates for text-to-music, repaint and lego, and measured
  `coload_gb` values.
- **Loop toolkit** (pure Python and numpy, no GPU). Snaps a clip to whole bars at its BPM,
  rotates it so the join sits mid-clip, crossfades with equal power, scores the seam (a level
  jump, a spectral jump, clicks), and encodes Opus or OGG for gapless playback.
- **The seam repair**, which uses both of the above. Rotate, repaint the window around the join,
  rotate back, re-score, and retry once.
- **Intensity sets.** One mood (for example a starport) is a calm bed plus layers (tension,
  combat), all sharing BPM, key and bar length, so they play in sync. Layers come from lego over
  the bed, or from cover when a whole alternate version is wanted.
- **Storage.** A `generated_audio` table (one row per rendered clip: prompt, model, seed, BPM,
  key, bars, duration, blob key, status). A `music_sets` table with its layers, owned per game or
  per setting. Both owner-only.
- **Jerv tools.** `generate_music` makes a one-off clip with a chat audio card.
  `make_loop` turns a clip, or a new prompt, into a seamless loop. `add_music_layer` adds a
  tension or combat layer to a loop. `build_music_set` queues a full set.
- **The table.** A looping Web Audio player on the play screen that fades layers on a bar line.
  A `set_music(mood, intensity)` tool for the GM (Vesper), on the same pattern as `show_picture`,
  plus an owner override and a mute.
- **A per-game music switch** (owner, 2026-12-13): `rpg_games.music`, beside the `pictures`
  switch scene pictures already have, toggled the same way. Off means the GM is not offered
  `set_music`, nothing is queued for the game, and the player stays silent.

## 4. Waves

**M0: Spike on the box.** Run ACE-Step 1.5 turbo and base (and XL if it may fit) in the box's
ComfyUI from the debug console. Measure resident memory beside Qwen4, render time per minute of
audio, and quality on three ambient prompts. Settle the open question of how to reach repaint
and lego: native ComfyUI nodes, the `ComfyUI-AceMusic` pack, or ACE-Step's own API server
(`acestep-api`) as a sidecar on the same ROCm base. Done when one 60 s instrumental renders on
the box and the numbers are written into §4.

**M1: Model and render path.** The catalog entry, provisioning (the supervisor's one-shot and
On-box models in the PWA), workflow templates and the driver. A music render goes through the
shared memory rules and lands a `generated_audio` row plus a blob. A debug-console probe route,
and fakes for tests. Done when a render from the debug API lands a playable file and the PWA
can install and uninstall the model.

**M2: Loop toolkit.** The DSP module above with fixture-based tests (synthetic tones and noise,
no model). Done at 100% on its seam scorer and bar math.

**M3: Seam repair and layers.** Repaint-the-seam, lego layers and cover variants on top of M1
and M2, with the seam-score retry. Done when a generated loop plays 10 minutes back to back with
no audible join, judged by the scorer and by the owner's ear.

**M4: Jerv tools.** `generate_music`, `make_loop`, `add_music_layer`, `build_music_set`, and the
chat audio card (play, loop toggle, download). Done when the owner asks Jerv in chat for an
ambient loop and gets one.

**M5: Music sets and the RPG library.** The `music_sets` store and RLS test. A queued batch
render from a list of moods (bridge, starport, wilderness world, derelict and so on) that runs
when memory allows, and per-game or per-setting ownership. A Settings or game page to see sets,
re-roll one layer and delete. Mocks first (three, per `reference/PROCESS.md`).

**M6: At the table.** The layered Web Audio player on the play screen, `set_music` for the GM,
the per-game music switch beside the pictures switch, and the owner's override and mute. Mocks
first. Done when a session plays with music that follows
the GM's intensity calls.

**M7: Later.** A house-sound LoRA trained on a few owner-picked tracks (ACE-Step trains one in
about an hour on 8 tracks on a 12 GB GPU). The Stable Audio 3 spike and catalog entry if it
runs.

## 5. What can run in parallel

Four tracks start on day one. They meet at the joins below.

| Track | Waves | Needs | Can start |
|---|---|---|---|
| **A. Model and render** (backend, supervisor, deploy) | M0 → M1 | the box for M0 | now |
| **B. Loop toolkit** (pure Python, numpy) | M2 | nothing, uses synthetic fixtures | now |
| **C. Player and screens** (frontend) | M5's and M6's mocks, then the Web Audio layered player built against static fixture loops | nothing | now |
| **D. Storage and contracts** (backend) | `generated_audio` and `music_sets` tables, RLS tests, store, the `rpg_games.music` switch, the tool and `set_music` contracts against a fake renderer | the row shape, agreed at the start | now |

**Joins:**

- **M3 (seam repair and layers)** needs A and B.
- **M4 (jerv tools)** needs A, B and D. Its chat audio card can be built in track C once D's
  row shape is fixed.
- **M5 (batch sets)** needs M3 and D. Its screens come from track C.
- **M6 (at the table)** needs C's player, D's `set_music` contract, and real sets from M5. Until
  then it can be tested with fixture loops.
- **M7** is independent once M1 lands.

So the critical path is **M0 → M1 → M3 → M5 → M6**. B, C and D run beside it without waiting
on the box.

## 6. Non-goals

Lyrics and vocals. Live, per-beat generation during play (the sets are made ahead). Music
leaving the box (no hosted music APIs). Training on owner-supplied copyrighted soundtracks
beyond the owner's own use.

## 7. Risks and open questions

- **ROCm on gfx1151.** ACE-Step is shown on AMD (the Ryzen AI and Radeon blog), not on this chip
  specifically. M0 decides.
- **Editing modes in ComfyUI.** If neither native nodes nor the community pack give repaint and
  lego on this image, the `acestep-api` sidecar path adds a container (its own profile, its own
  install button, no terminal).
- **Memory beside klein.** Pictures and music share ComfyUI. Two warm models may not both fit
  beside Qwen4. The render core's budget decides, and frees ComfyUI's own models before refusing.
- **Quality for ambient.** Unmeasured on this box until M0. Stable Audio 3 is the fallback for
  pure texture.

## 8. Where it touches the code

`backend/src/jbrain/image_gen/` (render core, catalog, comfyui driver, workflows),
`backend/src/jbrain/api/image_settings.py` (provisioning pattern),
`backend/src/jbrain/agent/imagemaketools.py` (jerv tool pattern),
`backend/src/jbrain/rpg/pictures.py` (the table's background-render pattern),
`deploy/docker-compose.yml` (`comfyui` service), `supervisor/` (provision one-shot).

## 9. Sources (2026-12-13)

- ACE-Step 1.5 paper: https://arxiv.org/abs/2602.00744
- ACE-Step 1.5 README (variants, metadata, editing modes, MIT): https://huggingface.co/TTS-AGI/ACE-Step-1.5-Backup/blob/main/code/README.md
- ComfyUI ACE-Step 1.5 docs: https://docs.comfy.org/tutorials/audio/ace-step/ace-step-v1-5
- ACE-Step 1.5 XL: https://gigazine.net/gsc_news/en/20260409-ace-step-1-5-xl
- ACE-Step on AMD: https://www.amd.com/en/blogs/2026/commercial-grade-ai-music-generation-on-amd-ryzen-ai-and-radeon-ace-step-1-5.html
- Stable Audio 3 Medium: https://huggingface.co/stabilityai/stable-audio-3-medium
- Stable Audio 3 memory and license: https://stability.ai/explainers/self-hosted-vs-api-generative-audio-choosing-a-deployment-model
- Stable Audio 3 in ComfyUI: https://docs.comfy.org/tutorials/audio/stable-audio/stable-audio-3.md
- Magenta RealTime 2: https://huggingface.co/google/magenta-realtime-2
