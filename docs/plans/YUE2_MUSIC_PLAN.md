# YuE2 on Gufo: a third, switchable music model beside ACE-Step

> **Status:** In progress · **Last verified:** 2026-12-20 · **Waves:** Y0✅ Y1✅ Y2🟡 Y3🟡 Y4◻️ Y5🟡 Y6🟡

**Built (Y0, done):** the catalog entry (`yue2-3b`, opt-in and probe-only, a
`gufo` backend with no workflow, pinned revisions) and the weight sync's nested folders, revision
markers, recursive prune of `gufo/`, and Update keeping installed opt-in models; and the
per-entry install: an opt-in model's own Download and Remove on its Settings row (and the debug
API's `POST /image/models/{id}/download|remove`), which never touch the recommended set; and the
service: `gufo-music` (`deploy/Dockerfile.gufo-music`, its static llama-swap config, the
compose service on the gatewayless `music` network) follows the weights through
`deploy/gufo-music-service.sh`, which the image-provision one-shot and Ops → Update run after
the sync; and the driver and the render core: `image_gen/gufo_music.py` (the job client that
polls, downloads the WAV and its ABC score, and encodes the MP3; the ABC header reader; and
`GufoMusicMemory`, llama-swap's running list and unload with no load path) and
`ImageRenderService.render_gufo_music`, whose backend switch frees a warm ComfyUI model before
a song and unloads a warm YuE2 before an image, routes Stop and the floor watchdog to the song's
own job, and stops and unloads a song before Settings' free and an opt-in Remove. And the debug
probe: `POST /api/debug/image/music-probe/start` with `model=yue2-3b`, the only caller that may
render it, reports the real length, the score and its header, the audio's own beat
(`audio_bpm`, the onset check), Gufo's phase timings and telemetry. Next: Y1, measuring it on
the box (Ops → Update, then Download on YuE2's row, then the probe).

**Which model, and the owner's switches (2026-12-20):** the owner asked first for YuE2 as the
default, then for ACE-Step by default with YuE2 for "any dedicated song with lyrics", XL when
an instrumental misses, and on/off switches for the three models. YuE2 sang over ambient beds
asked for with no lyrics on the box, although Gufo's docs say leaving the lyrics out is an
instrumental; the YuE team's own instrumental workflow (`skills/yue2-music/instrumental` in
their repo) plans the score, moves every note of its vocal voice into the instrumental voice
and renders from that score, and still says to listen for vocal leakage. So:
`generate_music` (v7) with no `model` sends a song with sung lines to YuE2 when it is usable
(installed, switched on, wired) and can take it (en or zh, at most 360 s, 4/4), and everything
else to the first ACE-Step model switched on; `model: yue2` with no sung line is refused; the
tool tells jerv an ACE-Step song that missed goes to YuE2 next and an instrumental that missed
to `xl`, never YuE2. The switches are `app.settings` key `gen_models_off` (catalog ids),
`PUT /api/settings/image/models/{id}/switch` (music models only), a switch on each music row
under Settings → On-box models → Image models, read per request by the render core
(`ImageRenderService._music_entry` refuses an off model before any spend, and a blank model is
the first ACE-Step model on), by the Music screen (an off model leaves the model row; Lyrics
move the untouched Standard to YuE2) and by `generation_models`, which marks an off model.
The instrumental workflow is a candidate follow-up: our driver already has `plan_only` and
`score`, but it wants testing on the box first.

**Built ahead of Y1 (Y2, held off by `probe_only`):** migration 0326 (`finish`, `score_abc`,
insert-only) with its RLS test; `ImageRenderService.music` storing a YuE2 song with the score
header's tempo, key and metre; `GET /api/music/generated/{id}/score`; `generate_music`'s
`model: yue2` (no cap unless asked, en/zh, a cap too short for the lyrics refused) and
`make_loop` refusing it until Y4; `generation_models`' YuE2 notes; and the Music screen's
three-way model row (owner's pick A of `docs/mocks/yue2-music-model/`) with the cards' *ended
early*. What stays for Y2's exit: `probe_only` off and `generate_music.tool`'s description of
when to pick `yue2`, both once Y1's numbers are in, so jerv is never told of a model it can't
use.

**Built ahead of Y1 (Y6, make it longer and change key or tempo):** `music/abc_reshape.py`
transposes a score (each note's pitch read from the old key and bar, written back against the
new key and bar, chord symbols moved with it), sets its `Q:` tempo, and adds bars at its end
(the closing bars again as an instrumental tag, the sung voice resting), all in code with no
model; `music/splice.extend` keeps the source up to the bar the new music starts on and the new
take from there; `edit_music` gains `key`, `tempo` and `longer` (version 2); the ask bar's
prompt plans them and the route does them to the score; and the Score tab gets Key, BPM and
Longer with a plan to apply (`POST /api/music/generated/{id}/reshape`, no model). A key or tempo
renders the whole song again and works once YuE2 is offered; longer is a splice, so it waits for
`YUE2_BEAT_CHECKED` like the other window edits.

The owner asked on 2026-12-18 to look into running YuE2 through
[Gufo](https://gufo.blog/docs/0.43.0/models/yue2) "vs ace". The research reply found that YuE2
scores higher than ACE-Step 1.5 on sung songs. It is also about half as fast, sings only
English and Chinese, and runs on Gufo's experimental media server. The owner then asked for it
to be switchable ("Ideally they could be switchable"), asked whether it would sit beside the
language model ("Would it co reside?"), and asked for this plan: "Switchable in tool call, load
unload behavior, here or is the way off image generation etc."

So this plan adds YuE2 as a **third music model**, chosen per render beside ACE-Step standard
and XL, in jerv's `generate_music` tool, on the Music screen and in the debug probe. It is
**loaded and unloaded the way image and ACE-Step renders already are**: it loads on the first
render, stays warm for the owner's keep-warm time, and is unloaded after that. It is never
co-resident with another render model, and it never evicts the language model. ACE-Step stays
the default and keeps loops and RPG sets. This plan is a sibling of `MUSIC_GEN_PLAN.md`: it
reuses that plan's render core, library, lyric check, covers and jobs, and changes none of them.

Figures are marked as Gufo's published numbers, M-A-P's published numbers, our measurements,
or *estimates*. Gufo source paths are relative to its repository at tag `v0.43.0`, written as
`gufo:path`.

## 1. What YuE2 is

YuE2 3B (M-A-P with HKUST, released September 2026) writes a song in two steps. It first
plans a readable **ABC score** (melody and chords) from a style prompt and tagged lyrics. It
then renders 48 kHz stereo audio that follows the score: semantic tokens on the model's
autoregressive half, a 32-step flow-matching solve on its non-autoregressive half, and an
Oobleck VAE decode. You can edit the score and render again.

| | ACE-Step 1.5 (what the box runs) | YuE2 3B on Gufo |
|---|---|---|
| Song quality, WildSongBench (M-A-P's table, self-reported) | 6.01 | 6.73 (Suno v5 6.87), scored with the `YuE2-Vae-legacy` decoder; Gufo recommends the newer `YuE2-Vae` for listening, which this plan pins; the legacy decoder is not fetched |
| Lyric phoneme error rate (same table, lower is better) | **7.46%** | 8.44% |
| Covers, SHS100K CLEWS mAP (same table) | 0.024 | 0.647 with a full score |
| Speed on Strix Halo | about 2× real time (measured 2026-12-13: a 2 min track in 59 s) | 43.6 s of audio from a supplied score in 24.0 s, plus about 20 s to plan a 930-token score (Gufo, 2026-12-12). A full song is *estimated* at about real time |
| Length | 10 s to 8 min, set by the caller | the model chooses and stops on its own, at most 360 s. `duration` only sets a lower maximum |
| Controls | BPM, key, metre, language, length, seed | prompt, lyrics, seed, steps, guidance, planning mode, a score in or out. No tempo, key or language fields (`gufo:docs/models/yue2.md`) |
| Languages | about 50 encoder codes | English and Chinese |
| Weights | MIT | CC BY-NC 4.0, with individuals allowed to monetize their songs |
| Runtime | ComfyUI, ROCm | `gufo serve audio-generation`, ROCm, **experimental**: "the routes, fields and job objects may change in any release" (`gufo:docs/internal/server.md`) |
| Download | ~9.3 GB (standard) | 7.26 GB model + 0.53 GB VAE (`gufo:src/models/yue2/models.lock.json`) |

Gufo's YuE2 provider declares `prompt` (required), `lyrics`, `score` (ABC), `plan_only`,
`guidance`, `steps`, `seed` and `duration` as a maximum, and a `gufo.planning` option of
`full`, `melody` or `off` (`gufo:src/models/yue2/provider.cpp` `Capabilities`). It does **not**
declare `reference_audio`, `bpm`, `key`, `beats_per_bar` or `language`, so Gufo answers 400
`unsupported_parameter` to any of them. The cover numbers above come from M-A-P's own pipeline,
which transcribes a recording into a score. Gufo has no route for that, so covers are out of
scope here (§9).

## 2. Decisions

| Decision | Choice | Why |
|---|---|---|
| Replace ACE-Step or add beside it | **Add.** ACE-Step standard stays the default everywhere | YuE2 is slower, takes no tempo, key or language, and its weights are non-commercial. ACE keeps loops and RPG sets (Y4 decides whether YuE2 can make loops) |
| Where it runs | Its own container, **`gufo-music`**, separate from both ComfyUI and the Gufo LLM engine | Gufo serves one capability per process (`gufo serve audio-generation` is its own launcher, `gufo:src/serving/media/media_serve_launch.cpp`). It must not depend on which LLM engine is selected, and the Gufo engine plan's "never co-resident with another engine" rule is about LLM engines, not this |
| Image | `deploy/Dockerfile.gufo-music`: **Gufo's stock runtime image pinned by digest** (the same v0.43.0 digest `gufo-probe` runs) plus llama-swap at the engines' pinned commit, copied in from a Go build stage as `Dockerfile.gufo` does | YuE2 needs none of our Gufo patches, and the stock release builds every extension, YuE2 included (`gufo:extensions.lock`). It still carries Gufo's patched ROCm runtime (`rocr-fixed-cwsr-rocm10.patch`, queues kept resident under memory pressure): the release packaging refuses a bundle that does not select it (`gufo:tools/ci/linux_artifact.py`). That is read from source, so the image build fails unless the `gufo` wrapper's first library path holds the HSA runtime (`deploy/Dockerfile.gufo-music`), and Y1 reads the running process's mapped libraries on the box to confirm the patched ROCr is the one loaded. That avoids the Nix build. Y0 confirms the stock binary finds a YuE2 provider (exit status 2 means it didn't). A new digest is a reviewed PR, never `:latest` |
| How it loads and unloads | **llama-swap in front of `gufo serve audio-generation`**, so the process starts on the first request and is killed on unload. The render core owns the timing (§3) | Gufo's media server loads its weights at start and has no idle unload. Only a process exit returns its memory and its GPU queues (`gufo:docs/internal/server.md`, "Hardware compute queues": queues are "never released" while a process lives). llama-swap is how the box already starts and stops model processes, and the API already speaks to it |
| Weights | Under the image-models mount (`comfyui-models/gufo/YuE2-3B/` and its `vae/` subfolder, where Gufo looks for the decoder: `gufo:src/models/yue2/config.cpp` `IsVaeDirectory`), pinned to M-A-P's revisions `8f24312f` and `152733a1`, synced by `image-models-sync.sh` once it learns nested folders and revisions (§7) | One mount, one sync script, one prune, and one page-cache drop (`local_weights.drop_image_model_page_cache` already walks the whole mount for `.safetensors`). Ops → Update and Settings install it with no terminal step (CLAUDE.md #10) |
| Install by default | **No.** It's an opt-in download from Settings (`recommended=False`). Once installed, Ops → Update keeps it | 7.8 GB and non-commercial weights. The owner can ask for it to be recommended, as they did for ACE XL. Before Y0 every catalog entry was recommended and nothing installed one entry alone, so Y0 built a per-entry install and remove (§7): the model's own Download and Remove on its Settings row, a one-shot that names only it |
| Catalog | An `ImageModel` entry `yue2-3b`, `kind="music"`, with a new field `backend="gufo"` (default `"comfyui"`) | Everything that lists, installs, sizes or admits music models already reads this catalog, so YuE2 appears wherever ACE XL does |
| Switch | Per render, by model id: `model: "yue2"` in the tool call, a third choice on the Music screen, `model=yue2-3b` on the API and the debug probe | Matches how ACE XL is chosen today (owner, 2026-12-13: "keep both, switch between them") |
| Fields YuE2 can't take | BPM and key are folded into the prompt as words ("88 BPM, D minor"), which is how Gufo's own example writes them. Metre is dropped from the request. A language other than `en` or `zh` is refused before any spend | Refusing BPM and key would break every caller that passes them out of habit. Gufo would 400 on them, so they are never sent as fields |
| Stored BPM, key, metre | Read from the planned score's header lines, mapped onto the stored formats: `Q:<note>=<n>` gives the BPM in quarter notes (`Q:1/4=88` is 88, `Q:1/2=60` is 120, `Q:3/8=60` is 90, a bare `Q:88` is 88), clamped to 40-200, and Y4's loop grid reads the metre with it; `M:4/4`, `M:2/4`, `M:3/4`, `M:6/8` give `"4"`, `"2"`, `"3"`, `"6"` (the only metres `render.MUSIC_METRES` allows; `M:C` is 4, `M:C\|` is 2, anything else falls back); `K:D`, `K:Dm`, `K:Dmin`, `K:Dmaj` give `"D major"` or `"D minor"` (a mode such as `Ddor` or `Gmix` maps to the parallel minor or major by its third, and an unparseable key falls back). Each line falls back to the request's hint, then to `MUSIC_DEFAULT_*`. Every mapping and fallback has a unit test | `generated_music.bpm`, `keyscale` and `timesignature` are NOT NULL, and the card, the library and `make_loop` read them |
| Output | WAV from Gufo, encoded to MP3 in the API with `soundfile` (already a backend dependency, `music/loop.py`), stored as `audio/mpeg` like every track | One media type for the card, the library, JShare and the lyric check. Y0 checks that the box's libsndfile writes MP3, and falls back to storing FLAC (`audio/flac`, which the lyric checker and loop reader already read) |
| Language model | Never evicted. A render that doesn't fit is refused with the numbers, and the owner may lend the model away, exactly as for ACE (`image_gen/llm_lend.py`) | The owner's standing rule (2026-12-13) |

## 3. Load and unload: the same as image generation

The render core (`image_gen/render.py` `ImageRenderService`) already runs every picture and
every ACE-Step track under one lock. Each render is admitted against free memory, watched while
it runs, and then left warm for the keep-warm time or released. YuE2 joins that core as a
second **backend** behind the same lock. Nothing about the lifecycle is new; only the free and
interrupt calls go to a different place.

| Moment | ComfyUI models today | YuE2 under this plan |
|---|---|---|
| A render is asked for | `_budgeted` takes the lock. A different warm model is freed first (`_release`, then `_await_freed`) | Same. A warm ACE or klein model is freed through ComfyUI's `/free` before a YuE2 render, and a warm YuE2 is unloaded through llama-swap before an ACE or klein render. `_warm` now records which backend holds it |
| Admission | `_admit`: free memory above the floor must cover `coload_gb + coload_gb_per_min × minutes`, or `max(coload − weights, 6 GB)` when warm. On the Gufo LLM engine, the ledger term and the render pause also apply | Same code, YuE2's own catalog figures (§4). With no length asked for, it is sized for the full 360 s. The Gufo-engine pause (`gufo_render_pause`, on a kernel without the eviction fixes) applies unchanged, since a YuE2 process is another ROCm process beside Gufo |
| Load | ComfyUI loads on the first node that needs the weights | llama-swap starts `gufo serve audio-generation` on the first `/upstream/yue2-3b/…` request and waits for its health check. The watchdog drops the load's page-cache copy every second, as it does now |
| During | `_watch` samples free memory and interrupts at the floor | Same watchdog. For YuE2 the interrupt **is the unload**: one job runs per process, so killing the process stops it whether it is loading or rendering, frees its memory at once, and needs no job id in the core and no `DELETE` passthrough |
| After success | Warm for keep-warm (Settings, default 5 min, "never" keeps it), then `_release` | Same timer and setting. `_release` calls llama-swap's unload for `yue2-3b`, so the process exits and returns its memory and GPU queues |
| After a failure or a floor stop | Released at once | Same, released through **the rendered model's** backend, not the warm one: `_warm` is still unset after a failed cold render (`_settle` sets it only on success), so a dispatch on `_warm` would free ComfyUI and leave YuE2 loaded with no timer. `_settle`, `_watch` and the quiet interrupt therefore take the model being rendered |
| Settings "free memory", the ComfyUI on/off toggle, image provisioning and removal, and chat's Stop render | These call ComfyUI directly and then `mark_cold()` (`api/image_settings.py`), and Stop interrupts ComfyUI only | Moved onto the core: free memory, the toggle and provisioning interrupt any render in flight first and then call `free_now` with a bounded wait (they return at once today, and must not hang behind a 6 min song, the reason `apply_keep_warm` never waits on the lock), and `free_now` releases **every** backend that holds a model (checked against llama-swap's running list, not only `_warm`), and still frees ComfyUI unconditionally, as the Settings action does today. That also applies to the language-model lend's give-back (`llm_lend.py`), which is intended; the lend keeps its unbounded wait, since it must find the room it gave up. Stop calls a core `interrupt()` that reads the in-flight model without taking the lock and dispatches on its backend. Otherwise each would forget a warm YuE2 while its process stays loaded |
| API restart | ComfyUI keeps its process but the core boots cold, and boot clears render holds | On boot the API unloads `yue2-3b`, so a model the core no longer tracks can't sit warm with no timer. llama-swap's own `ttl` is left at 0 so it never races the core's timer |

The free and interrupt calls move behind one small protocol per backend: `ComfyUiMemory` today,
plus `GufoMusicMemory` (unload and a running check; its interrupt is the unload). The render
core picks the protocol from the `backend` of the model being rendered, and a release with no
render in hand releases every backend. The `ImageGen` protocol's `generate_music` is
dispatched the same way: ComfyUI's driver for ACE, and a new `image_gen/gufo_music.py` driver
for YuE2. That driver posts the job, polls it for `gufo.phase` and progress, downloads the WAV
and the score, then deletes the job. An interrupt (Stop, the floor stop, Settings free) first sets the render's **stopped** flag and
cancels the driver's call, waits for that call to end, and only then unloads, so no poll can
follow the unload. As a second guard, every upstream call after the first checks llama-swap's
running list and counts only `ready` as running (the list also shows `starting` and `stopping`): a `/upstream/yue2-3b/…` call to a process that crashed or was unloaded
would make llama-swap cold-load it outside admission, the path that once froze the host
(`api/debug.py`, `test_llm_load_guard_chokepoint.py`). Only the first `POST` of a render, made
inside the admitted lock, may start the process.

`ImageGen.generate_music` returns bytes today, and `music()` stores the requested length, BPM,
key and metre. It changes to return a small result (audio, media type, real duration, BPM, key,
metre, score, finish), filled from the request by the ComfyUI driver and from the WAV and the
score by the Gufo driver, and `music()` stores the result's values.

## 4. Memory, and the GPU pairing risk

**Footprint (estimate, measured in Y1).** The weights are 7.26 GB of BF16. Gufo adds 2.5 GiB of
12-bit decode copies made at load (`gufo:docs/internal/models/yue2/BENCHMARKS.md`). The BF16
K/V cache covers a context of at most 24,576 tokens, and the FP32 VAE about 1 GB more. M-A-P
measured an 11.2 GiB peak on an RTX 4090 with full planning, and 14.1 GiB at the maximum
context. The catalog starts at `vram_gb=11`, `coload_gb=16` (adding the transient page-cache
copy) and `coload_gb_per_min=0.5`, so a 6 min song asks about 19 GB. That is close to ACE
standard's measured 14 GB plus 1 GB a minute, and far below the room ACE XL already gets beside
the language model. Y1 has since replaced these figures with the debug probe's `peak_gb` (`vram_gb` 10, `coload_gb` 23, the per-minute term kept; see Y1's results), as
`MUSIC_GEN_PLAN.md` did for ACE.

**Two ROCm processes.** This is the real risk. On 2026-12-18 the first render beside the Gufo
LLM engine hung the box hard enough to need a power cycle. The leading suspect is two ROCm
processes on the GPU at once (`GUFO_ENGINE_PLAN.md` §3). YuE2 adds a ROCm process **even on the
Pooled engine**, where the language model runs on Vulkan but ComfyUI's ROCm process stays alive
(its models freed) between renders. So Y1 must show YuE2 rendering beside an idle ComfyUI on the
Pooled engine before anything is offered:

- Under memory pressure on this chip, queue eviction hits every process's queues. Gufo's ROCm
  carries a patch for that, and ComfyUI's does not.
- gfx1151 maps eight compute queues across all processes, and every HIP process takes two on
  its first dispatch, so **four HIP processes** is the ceiling
  (`gufo:docs/internal/server.md`). Y1 reads `gufo-music`'s `queue_budget` log line, through
  the supervisor's logs route, to count what else holds queues.
- **Fallback if the pairing is unsafe:** while YuE2 is warm, the render core stops the
  `comfyui` container through the supervisor's `/stop`, and starts it again on release. That
  costs a ComfyUI restart (about 10 s) the next time an image or ACE render follows a YuE2 one.
  It's built only if Y1 needs it.
- On the Gufo LLM engine, on a kernel without the GPU eviction fixes, `gufo_render_pause` refuses
  every render that isn't lent the language model. YuE2 inherits that unchanged; on a fixed kernel
  (the box's 7.3.9) nothing is paused, YuE2 included.

## 5. Switching

| Surface | Today | With YuE2 |
|---|---|---|
| `generate_music` tool (`agent/tools/generate_music.tool`, `agent/musicmaketools.py` `_MODELS`) | `model`: `standard` or `xl` | `standard`, `xl` or `yue2`. The description says when to pick it: a sung English or Chinese song where the vocal matters most, when the owner names it, or when the owner wants the score. It also says the model chooses the length (`seconds` becomes "at most"), that it runs at about real time, and that key and BPM become hints. A non-`en`/`zh` `language` is refused with that sentence. `make_loop` refuses `yue2` until Y4 |
| `generation_models` (`agent/genmodeltools.py`) | Lists the image and music models, installed and warm | YuE2 listed with its argument value `yue2` and a one-line note |
| Music screen (`frontend/src/screens/MusicScreen.tsx`) | An XL toggle | A three-way model choice (Standard, XL, YuE2). YuE2 shows "Download in Settings" until installed. With YuE2 chosen, Key and BPM read as hints, Metre is hidden, Length becomes "Up to" with Auto as the default, and Language offers English and Chinese only. A mock comes first (`docs/reference/DESIGN.md`), and the owner picks |
| Music API (`api/music_render.py`) and debug probe (`api/debug_image.py` `/music-probe`) | `model` is one of `render.MUSIC_MODELS` | `yue2-3b` added to `MUSIC_MODELS` in Y0, refused outside the probe until Y2. Validation moves per model, in the core (Y0): the length cap is 360 s for YuE2, and the language set is `en` and `zh` |
| Settings (On-box image models) | One Download for the recommended set | Per-entry Download and Remove (Y0); YuE2 appears with its size and its licence line |

**Lyric fit.** For ACE, `_sung_seconds` sizes a song to its lyrics and refuses a length too
short for them, since ACE drops lines that don't fit. YuE2 chooses its own length. A song is
sent with no `duration` unless the caller asked for one, and a cap shorter than the lyrics'
estimate is refused with the same sentence. The lyric check (whisper lined up against the
lyrics, `music/lyric_check.py`) runs unchanged on the result.

**Seeds.** Gufo draws from its own generators (a 64-bit MT19937 for sampling, a 32-bit one seeded from the seed's low 32 bits for the flow noise), so a seed reproduces Gufo's output, not
upstream's. The seed is stored and "Reuse" works as it does now. A YuE2 seed is never fed to ACE.

**Duration and timeouts.** The stored `duration_s` is the WAV's real length, read when the MP3
is encoded. The driver's wait is `music_timeout(cap or 360)` (3 s per second plus 4 min), which
covers an estimated real-time render with room to spare. Gufo's `gufo.finish: "truncated"`
(a token budget hit) is stored in a nullable `finish` column written at insert (Y2's migration), and shown
on the card ("ended early"), since the audio still plays. `music_timeout` never goes under the
box's configured ComfyUI wait (`settings.comfyui_timeout`, 1800 s by default), so short YuE2
songs get that floor too.

## 6. The score (Y3)

The planned ABC score is YuE2's one capability ACE has nothing like, and the reason to keep it.

- `generated_music.score_abc` (text, nullable) lands in Y2's migration with `finish`, so every
  YuE2 track keeps its score from the first render. Both are written once at insert into the
  owner-only table, outside its column-level UPDATE grants (0306, 0307, 0313), so no grant changes, and the existing RLS integration
  test (`test_generated_music_pg.py`) covers the new columns.
- `GET /api/music/generated/{id}/score` returns it as `text/vnd.abc`. Playback gains a **Score** action
  that shows the score as editable text. Notation is **read-only and only if cheap** (owner,
  2026-12-18: "No notation at this time. Unless is easy"): a preview under the text, drawn by
  abcjs's `renderAbc` into an SVG and redrawn as the text changes, loaded lazily so it costs the
  rest of the PWA nothing. Editing stays in the text; there is no click-to-edit on the notes.
  It goes in only if abcjs's licence checks out as MIT at the pinned version and the preview
  lands in about a day; otherwise Y3 ships text alone. The new frontend dependency goes through
  `package.json`, and abcjs joins `scripts/dev-setup.sh`'s "npm deps of note" line in the same
  PR (CLAUDE.md #8). A mock of the Score view (text, plus the preview if it goes in) comes first
  (`docs/reference/DESIGN.md`), and the owner picks.
- **Edit and render again:** the owner edits the score, the style or both, and the API renders
  it with `score` set, the same lyrics and seed, the style as edited (owner, 2026-12-18:
  "make a song, and then say 'remove the drums'": the score carries melody, chords and words,
  and the instruments come from the style, so dropping one is a style edit; it is a new take,
  and the vocal and mix differ a little — keeping the exact take is Y5's stems), and `gufo.planning` at `full` or `melody` (Gufo refuses
  a score with planning `off`). The result is a new row whose `source_id` points at the original, the
  pattern loops already use.
- jerv gets `track_score(music_id)` to read a score and **one** `edit_music(music_id, …)` tool
  that carries the whole change in one call (owner, 2026-12-18: "make sure agent tool is updated
  to be not peacemeal"): `style`, `score`, `lyrics`, and a `section` (+ `occurrence`) or
  `start`/`end` window. Y5 adds `remove` (stems) and Y6 `longer`, `key` and `tempo` to the same
  tool, never a new one. `generate_music` stays for new songs. Both are wired only once YuE2 is
  offered (`probe_only` off), so jerv is never handed a tool that can only refuse.
- **Redo a part:** a window re-render keeps the source's audio outside the window sample for
  sample: the new take is cut in on the source's bar lines with an equal-power seam
  (`music/splice.py`). A section is found by the lyric check's line times ("the second chorus").
  Gated on Y1's beat check (`gufo_music.YUE2_BEAT_CHECKED`): a bar line is only where the music
  turns if the audio keeps the score's tempo.
- **The song page** (owner's pick 2026-12-18, A with B's ask bar, `docs/mocks/music-reimagined/`):
  Generate and Library fold into **Create | Songs**; a song opens its own page with the player,
  section bands from the lyric check under the waveform (tap one: Redo this part, Edit words,
  Edit notes), an ask bar ("remove the drums") that jerv plans through `edit_music` and the owner
  applies, and tools in tabs: Score (the notation, text and style of `docs/mocks/yue2-score/` A),
  Lyrics, Stems (Y5), Versions (Y6), More. Create gets model cards and Sketch the score. The tool
  checks the edited score is non-empty, and Gufo validates the rest.
- **Sketch the score:** `plan_only` writes a score with no audio in about 20 s, so jerv or the
  owner can look at the song's shape and change it before spending a render (owner's pick,
  2026-12-18: a standard step on Create, through `POST /api/music/sketches`, a job like a
  render's; jerv's `generate_music` gains `sketch` and `score` with its YuE2 description at Y1).

## 6b. Stems and a mixer (Y5)

Planned and built 2026-12-18. The Stems tab is built on mock A of `docs/mocks/yue2-stems/`, the
recommended one, while the owner picks.
"Remove the drums" from Y3 renders a new take. Y5 keeps the take: the finished audio is split once
into four stems and mixed back without, or under, the ones the owner turns down.

- **The model: Demucs `htdemucs`** (Hybrid Transformer Demucs v4, four stems: drums, bass, vocals,
  other), from `adefossez/demucs` 4.1, which now hosts its weights on Hugging Face. The code is
  MIT. The weights were trained on MUSDB18-HQ plus Meta's own data, and the author gives them no
  licence beyond "research"; this is one owner's private box, with nothing published, so that
  fits, and it is noted here so a future share of stems knows. BS-RoFormer separates vocals a
  little better, but its checkpoints come from the UVR community with mixed licences, and the
  2026 comparisons put htdemucs within about 1 dB on everything but bass. `htdemucs_ft` (four
  fine-tuned models, about 4x the time) is a later option, not the default.
- **Where it runs: the CPU, in a new stock sidecar `stems`**, the pattern `rapidocr` set
  (`deploy/Dockerfile.stems`, CPU PyTorch, the weights baked in at build so Ops → Update brings
  it up with no Settings download). The GPU path would put a second ROCm process beside the
  render models, the pairing §4 calls the real risk, and would hold the render lock that songs
  and images share. On the CPU it never touches the language model's memory or the render core's
  admission, and needs neither. **Memory** (estimate, measured on the box when it lands):
  htdemucs splits in 7.8 s segments, so its peak does not grow with the song; about 1.5-2.5 GB
  resident while it runs, under a 4 GB `mem_limit`. It lazy-loads and unloads after an idle
  timeout, as `rapidocr` does. **Time** (estimate): Demucs's own figure is about 1.5x the track
  on an older CPU; on the box's 16 Zen 5 cores, capped at 8 threads so the language model's
  host work keeps its share, *about a minute or two for a 3 min song*. The split is a job like
  a render's (`music/jobs.py`), so the page can be left. The sidecar sits on an `internal: true`
  network shared only with `api`, since it is handed the owner's audio. **Measured** in a 4-core
  container: a 3 min stereo song split in 82 s with a 2.0 GB peak; on the box's 8 threads it
  should take well under a minute. Y1 records the box's own figure. The api sends its own decode
  of the track as a 24-bit FLAC, and the sidecar answers with four FLACs at the same rate and
  length.
- **Stored stems:** a `stems` jsonb column on `generated_music` (migration 0327, joining the
  column-level UPDATE grant like the lyric check, under the table's owner-only RLS, with its
  integration test). It maps each stem to two blobs: a 24-bit FLAC that a mix subtracts, and an
  MP3 that the tab plays. A song is split once, and its stems are read back after that.
- **The mix:** `music/stems.py` mixes the original take and its stems, numpy work off the event
  loop: `out = original − Σ (1 − gain_i) × stem_i`. With every gain at 1 that is the original,
  sample for sample, and dropping the drums subtracts only the drums, so whatever the four stems
  missed stays in. Vocals only and karaoke are presets (vocals alone; vocals at 0). Gains run
  0-150% in the API, and 0-100% on the tab. The result is a new `generated_music` row with `source_id` set to the original, as a
  loop is, titled "<title> (no drums)" or "(karaoke)", with the same model, seed, BPM, key, metre
  and score, so Y6's Versions tab lists it like any other version.
- **The page:** the Stems tab (`StemsTab.tsx`, on every track but a loop) offers Split the first
  time, then plays the mix live while the song plays. The four stem MP3s play on their own audio
  elements, each through a Web Audio gain (iOS ignores an element's own volume), kept within
  80 ms of the main player, which is muted while the mix differs from the take. The first touch
  of the mixer wires the gains and starts each stem once, since iOS starts audio only from a tap. Decoding the stems into Web Audio buffers would cost about 250 MB on a phone for a
  3 min song. A preview can drift a few milliseconds and still sound right as a sum of stems;
  the subtraction Save does on the box can't, which is why it is done there. Nothing is rendered
  until Save. The ask bar's stems plan switches to the tab, splits the song if it has no stems,
  and saves the mix.
- **jerv and the ask bar:** `edit_music` gains `remove: [drums | bass | vocals | other]`, and
  `keep: [...]` for "just the vocals". It works on ACE-Step and YuE2 tracks alike, splits first
  if the track has no stems, and is refused with `score`, `style`, `lyrics` or a window in the
  same call (a mix keeps the take; the others make a new one). `edit_music` is offered wherever
  the stems sidecar is, before YuE2 is: there it takes only `remove` and `keep`, and says so,
  until Y1 lifts `probe_only`. `edit.prompt`, `EditPlan`,
  `EditPlanOut` and `MusicEditPlan` learn `remove` and `keep`, so "remove the drums" on the ask
  bar now plans the stems mix instead of a new take with "no drums" in the style, unless the
  owner asks for a new take.
- **Not here:** per-section mixes (drums out of the chorus only), more than four stems
  (`htdemucs_6s`'s guitar and piano are weak by its own author's account), and stems as an
  export (Y6's export can add them).

## 7. Seams in this repo

Paths are under `backend/src/jbrain` unless shown otherwise.

| Seam | Today | Change |
|---|---|---|
| Catalog | `image_gen/catalog.py` `ImageModel`, `ImageFile`, `MODEL_SUBDIRS` | `backend` on `ImageModel` (default `"comfyui"`); on `ImageFile`, `revision` (default none, the repo's main as today), with no other placement change: the model and VAE files land in their own folders by `dest_subdir`; the YuE2 files' `dest_subdir` is `gufo/YuE2-3B` and `gufo/YuE2-3B/vae`, and only its first part is checked against `MODEL_SUBDIRS` (`test_image_catalog.py`, the sync's keep-by-subdir logic); `weights.is_provisioned`, `weights.weights_size_gb`, the sync's manifest check and its disk sizing all resolve the same paths; `workflow` becomes optional for `backend="gufo"`, and the catalog test requiring a ComfyUI template skips those entries; the `yue2-3b` entry with its file list (`model.safetensors`, `config.json`, `generation_config.json`, `yue2_generation_config.json` (without which Gufo won't take the folder as a model, `gufo:src/models/yue2/config.cpp`), `weights_manifest.json`, `qwen.tiktoken`, and the VAE's `model.safetensors`, `config.json` and `weights_manifest.json`; no `assets/` and no `*.whl`, matching Gufo's lock), and `gufo` added to `MODEL_SUBDIRS` with the sync script's `MANAGED_SUBDIRS` (a unit test holds the two lists together) |
| Weights sync and install | `deploy/image-models-sync.sh` places every file at `<subdir>/<basename>`, checks only that a file exists, prunes only the top level of each managed subdir, and syncs the recommended set unless given ids; `/image-provision` passes no ids and recreates only `comfyui` | The sync places each file under its nested `dest_subdir`, passes `--revision`, and writes a `.revision` marker per pinned folder so a changed revision downloads again; the prune walks `gufo/` recursively. A **per-entry install and remove**: ids from Settings, validated against the catalog and shell-quoted as `_rebuild_command` does, through the API and the supervisor's `/image-provision` (and a new remove one-shot) into the sync. The one-shot, not the sync, then builds `jbrain2-gufo-music:local` and runs `compose up` for `gufo-music` (and recreates `comfyui` only when a ComfyUI entry was among the ids); remove stops `gufo-music` when the last gufo-backed entry goes. **Remove is offered only for non-recommended entries**, so Ops → Update (the recommended set plus every installed non-recommended entry) never re-downloads something the owner removed. Remove goes through the core like provisioning: interrupt, bounded `free_now`, then the one-shot. Y0 checks Gufo starts without the repo's `modeling_*.py`, or else the file list carries them (they are inert to Gufo, which reads safetensors) |
| Render core | `image_gen/render.py` `_budgeted`, `_release`, `_watch`, `free_now`, `_interrupt_quietly` | Dispatch by the **rendered** model's `backend` to `ComfyUiMemory` or `GufoMusicMemory`, and with no render in hand release every backend (§3). The "different warm model" check compares backends as well as base files. `render_music` builds a YuE2 spec in Y0, since Y1's probe needs it: an optional length capped at 360 s, `en` or `zh` only, BPM and key folded into the prompt, no metre. A `probe_only` model is refused by the core unless the caller passes an explicit `allow_probe_only`, which only the debug probe does (`_refuse_launcher_only` is an API-layer check, so the core needs its own) |
| Driver | `image_gen/comfyui.py` `generate_music` | New `image_gen/gufo_music.py`: post, poll (progress from `gufo.phase` and `gufo.completed`/`gufo.total`), WAV and score download, job delete, MP3 encode, ABC header parse. A fake beside `image_gen/fake.py` for tests |
| Memory client | `image_gen/gateway.py` (ComfyUI `/free`, `/interrupt`) | `GufoMusicMemory`: a small client that can only call llama-swap's `POST /api/models/unload/yue2-3b` (which returns once the process has stopped) and read its running list. It has no load path, so it is not a `LocalGatewayClient` and needs no GPU probe; the load-guard chokepoint test learns it and asserts that |
| Wiring | `main.py` builds the render service on the ComfyUI gate | `JBRAIN_GUFO_MUSIC_URL` is a fixed value in the `api` service's compose environment (`http://gufo-music:8080`), not an `.env` line, so no host script writes it. A YuE2 entry counts as ready when its files are present and `gufo-music` answers. The service comes up the way `comfyui` does today: the install one-shot (the supervisor's image-provision command) runs `docker compose --profile gufo-music up -d gufo-music` after the sync, `update-inner.sh`'s quiesce and unquiesce already stop and restart any running profile service, and its post-update step rebuilds the image and runs `up` for `gufo-music` when a gufo-backed entry's files are on disk. `deploy/jbrain` gains the same files-present rule so a host-side `jbrain up` matches. Boot unloads `yue2-3b` |
| Compose | `deploy/docker-compose.yml` `comfyui`, `gufo-probe` | A `gufo-music` service under its own profile, enabled when YuE2 is installed: `/dev/kfd` and `/dev/dri`, video and render groups, `memlock: -1`, `restart: unless-stopped`, the lockdown `gufo-probe` has (`seccomp=unconfined`, which ROCm needs; all capabilities dropped, no new privileges, read-only root, small tmpfs for `/tmp` and its home), the image-models mount read-only, Gufo's job root (`--root`) on a tmpfs sized for one 6 min WAV and its score, its own `music` network with `internal: true` shared only with `api` (the general `internal` network is not egress-free), and `gufo-music` added to the service-name deny lists in `deploy/egress/squid.conf` and `deploy/coder-egress/squid.conf` |
| llama-swap config | `llm/llama_swap_config.py` renders the engines' configs | A small static config for `gufo-music` (one model, `cmd: gufo serve --host 127.0.0.1 --port ${PORT} audio-generation --model /models/gufo/YuE2-3B --root …`, its health check, `ttl: 0`), pinned by a golden-file test. Y0 confirms `--model` takes a directory and which health path the media server answers |
| Update path | `deploy/update-inner.sh`, `rebuild-inner.sh`, `refresh-inner.sh` | Rebuild `jbrain2-gufo-music:local` and recreate `gufo-music` when a gufo-backed entry is installed. Never built or started on a stock deploy |
| Music data | `models/music.py` `GeneratedMusic`, migration 0301 and later | `finish` and `score_abc` (nullable, insert-only) in Y2's migration |
| Frontend | `MusicScreen.tsx`, `agent/views/musicCard.tsx`, `api/client.ts` | The model choice, field hints, an "ended early" badge, per-entry Download and Remove in Settings, Score in Y3 |
| Docs | `MUSIC_GEN_PLAN.md`, `docs/reference/SERVICES.md`, `docs/runbooks/DEBUG_ACCESS.md` | A pointer from the music plan to this one, a `gufo-music` service row, and the probe's `model` value |

## 8. Waves

Each wave is one or more PRs with tests in the same PR (CLAUDE.md #5), reviewed by spawned
agents before merge (CLAUDE.md #12).

### Y0 — the service, the weights and a hidden driver ◻️

The `gufo-music` image and compose service; the per-entry install and remove (sync, supervisor,
API, and Settings' Download and Remove buttons from a mock the owner picks); the catalog entry
with `recommended=False` and a `probe_only` flag that keeps it out of the Music screen, the tool
and `generation_models`; the weight sync with nested folders and revisions; `GufoMusicMemory`;
the driver and its result type; the core's YuE2 spec; the debug probe's optional length, its report of the real duration, the score, the phase timings from Gufo's job telemetry, and an onset check of the score's `Q:` tempo against the audio (tested against fixtures built from Gufo's own media API tests and docs, `gufo:tests/functional/music_service.py` and `gufo:tests/serving/api/media_api_test.cpp`, which Y1 re-records on the box); `_require`'s not-installed message saying "Download it in Settings" for an entry Update doesn't fetch; the docs pointer from `MUSIC_GEN_PLAN.md`, the `gufo-music` row in `SERVICES.md` and the probe's `model` value in `DEBUG_ACCESS.md`; and the render core's per-backend free and interrupt, with the
Settings free, toggle, provision and Stop routes moved onto the core. The debug probe
(`POST /api/debug/image/music-probe/start` with `model=yue2-3b`) is the only way to render with
it. `/api/music` refuses the `probe_only` entry. Unit tests cover the driver against a fake Gufo (job states, a 400 field, a truncated finish,
the ABC header mapping and its fallbacks), the backend switch in the core (a warm ACE freed
before YuE2 and the reverse, keep-warm, a failed cold YuE2 render unloading YuE2 and not only
ComfyUI, Settings free and Stop reaching a YuE2 render, no upstream call to a process that isn't
running, an interrupt during a poll never followed by another upstream call, a floor stop raising `ImageGenError` (not `CancelledError`) so `_budgeted` reports it as the floor refusal, Remove of a warm YuE2, boot unload), the sync's nested placement, revision marker and recursive prune, and the
llama-swap golden file.
**Exit:** CI green, and on the box YuE2 installs from Settings' Download, which builds the image
and starts the service, and is removed by Remove, with no terminal step.

### Y1 — measured on the box ✅

Run through the debug API with an owner token, on the Pooled engine with the language model
loaded: an instrumental at 30 s and 2 min caps, and sung songs with no cap. For each, record the
render time (cold and warm), `peak_gb`, `min_free_gb`, the phase split, the `queue_budget` log
line, and whether memory returns after unload. Also record whether the score's `Q:` tempo
matches the audio's beat, by an onset check in the probe, which Y4 needs. Then the ROCm pairing
check of §4: repeated YuE2 renders with ComfyUI up and idle, then a klein render straight after
a YuE2 one, with the box's hang reboot (#2384) as the backstop.
**Exit:** the catalog's `vram_gb`, `coload_gb` and `coload_gb_per_min` set from the
measurements, the pairing judged safe or the §4 fallback built, and results written into this
plan. If the pairing can't be made safe, the plan parks here.

**Results (2026-12-19, the box at `6399841`, Qwen4 Q8e on the Pooled engine, ComfyUI up).**
Eight probes through `POST /image/music-probe/start`, plus two klein renders between them:

| Render | Length | Render time | Peak GB | Score `Q:` → audio beat |
|---|---|---|---|---|
| Instrumental, first load, nothing else resident | 30 s cap | 36.9 s | 9.1 | 90 → 85.6 (171.2 halved) |
| Same, warm | 30 s cap | 30.7 s | 0.8 | 90 → 85.6 |
| Synthwave, warm | 2 min cap | 101 s | 1.6 | 120 → 122.1 |
| Sung pop, no cap | 64.6 s, complete | 51.9 s | 1.7 | 110 → 109.9 |
| Sung folk ballad, no cap | 81.9 s, complete | 60.0 s | 1.9 | 75 → 75.2 |
| Lo-fi, cold load with klein resident | 60 s cap | 65.6 s | 22.4 | 86 → 57.4 (two thirds) |
| Orchestral, cold load with klein resident | 30 s cap | 71.1 s | 21.5 | 100 → 200.5 (doubled) |

- **Memory.** About 9.1 GB stays resident once loaded, and it is all given back when the
  image model takes over: free memory rose from 50.5 to 63.0 GB before the next klein render.
  A cold load next to a resident klein peaked at 22.4 GB, well above the 16 GB first guessed.
  So the catalog now reads `vram_gb` 10 and `coload_gb` 23. `coload_gb_per_min` stays 0.5,
  since length adds little.
- **Speed.** Renders run faster than real time once warm, at 0.8× to 1.4× real time. The
  planner's phase takes 8 to 44 s.
- **Pairing.** klein rendered straight after YuE2 twice (52.5 s, then 22.9 s), and YuE2 straight
  after klein twice, with no hang. `GET /gpu` showed every sharing fix in place, and both ROCm
  processes evicting and restoring their queues. Judged safe.
- **Beat.** Sung songs keep the score's tempo to within 0.3%. Instrumentals are mixed: the onset
  check reads pads and lo-fi swing loosely, with one 5% gap and one two-thirds reading. Worse
  for splicing, YuE2's scores change metre mid-song (the ballad's score switches between `M:4/4`
  and `M:2/4` bars). A bar grid from one stored metre would drift off the real bar lines after
  the first change. **`YUE2_BEAT_CHECKED` stays False** until the splice reads bar lines from
  the score's own bar sequence (each bar's length from the `M:` in force). That follow-up gates
  *Redo this part* and *make it longer*.
- **Outcome.** `probe_only` is off: YuE2 is offered on the Music screen and to jerv. Y2's and Y3's exits wait only on the owner rendering a song from the PWA and from chat.

### Y2 — switchable everywhere 🟡

`probe_only` comes off. The `finish` and `score_abc` migration with its RLS test, the tool's `model: yue2`, its description and refusals,
`generation_models`, the Music API accepting it, and the Music screen's three-way
choice from the owner's picked mock. The card shows the model and "ended early". Tests: the
tool's argument handling (BPM and key folded into the prompt, language refused, `make_loop`
refused), and the screen's states (not installed, YuE2 chosen, a Reuse of a YuE2 track).
**Exit:** the owner renders a sung song with YuE2 from the Music screen and from chat, and the
same song with ACE, from the PWA alone.

### Y3 — the score 🟡

The score route; the song page that replaces Playback (`docs/mocks/music-reimagined/`, A with
B's ask bar) with its Score tab (the notation, text and style of `docs/mocks/yue2-score/` A);
render again from an edited score, style or words; the splice of a section or a window;
Sketch the score; and jerv's `track_score` and `edit_music`.
**Exit:** an edited score renders a new track linked to its source, from the PWA and from chat.
**Built** (2026-12-18): all of the above, with the splice refused until Y1 sets
`YUE2_BEAT_CHECKED`, and `edit_music` and `track_score` offered once YuE2 leaves `probe_only`.
The exit waits on Y1, as Y2's does.

### Y4 — loops from YuE2, if the beat holds ◻️

Only if Y1 found that the score's tempo and metre match the audio: `make_loop` accepts
`yue2`, with its bar grid taken from the stored BPM and metre (from the score) and its body
picked clear of the intro and the ending, as for ACE. If the beat doesn't hold, this wave is
dropped, and Y5 follows Y3.
**Exit:** a YuE2 loop plays seamlessly at the repeat on the box.

### Y5 — stems: take one instrument out of the exact take, and a mixer 🟡

Added 2026-12-18 at the owner's pick ("Both: prompt edit and stems"). A re-render from the score
with "no drums" in the style (Y3) is a new take; to keep the take the owner liked, the finished
audio is split into stems (drums, bass, vocals, other) by a source-separation model such as
Demucs, and mixed back without the ones dropped. It works on any track, ACE-Step or YuE2. To
be planned before it is built: the model and its licence, where it runs (a GPU service beside
the render models under the same admission, or the CPU), its memory beside the language model,
the stored result (a new row linked by `source_id`, like a loop), and jerv's tool
argument (`edit_music`'s `remove`, never a tool of its own) and the song page's Stems tab: per-stem
mute and level, a vocals-only and a karaoke version (the owner's pick of all eight, 2026-12-18).
**Exit:** "remove the drums" on a stored track gives a new track with the rest of that same
take, from the PWA and from chat.
**Built** (2026-12-18, §6b): the `stems` sidecar, migration 0327, the split, stem and mix routes,
`edit_music`'s `remove` and `keep`, the ask bar's stems plan, and the Stems tab on mock A. The
exit waits on Ops → Update building the sidecar on the box, and on the owner's pick of the tab.
**On the box** (2026-12-19): the first split failed: the URL `ADD` left the weights 0600 and
root's, and the sidecar runs as nobody, so `Dockerfile.stems` now makes them world-readable
before the `USER` switch. From chat, `edit_music` (and `track_score`) also find a song by its
name, since one made on the Music screen has no id in the chat; a chat song card's ⋯ opens the
song page directly, in the library or not. jerv also holds `edit_music`'s `levels` (a stem turned down or up, "drums at 50%") and `song_versions` (the Versions tab from chat: list, `show` one on a card, `keep` the pick).

### Y6 — the song's versions and reshaping 🟡

The rest of the owner's eight (2026-12-18, "All 8"): the song page's **Versions** tab (every
re-render, splice and mix links to its source, listed with a quick A/B switch to keep the best);
**make it longer** (bars or an outro appended to the score, re-rendered and spliced from that
bar on, so the start stays the exact take); **key or tempo** (the score transposed or re-tempoed
and rendered again); and **export** of the score as MIDI or a PDF of the notation. Each is an
`edit_music` argument or a song-page action, not a new tool.
Key, tempo and longer are built (see the top): `key` takes a key name that keeps the song major or
minor, or semitones; `tempo` is quarter-note BPM; `longer` is 1-32 bars, and with an edited
`score` it splices those written bars instead of the tag. Longer never comes with a key or
tempo, which re-render every bar.
**Exit:** each works from the song page and from chat, and a version list shows where each take
came from.

**Y6a (versions and export) is built.** `GET /api/music/generated/{id}/versions` walks the
`source_id` links up to the oldest stored version and down to everything made from it, on the
owner's RLS-scoped session (a recursive CTE in `GeneratedMusicRepo.family`, tested in
`test_generated_music_pg.py`). Every take of a stored song now links: the score edits and
part-redos as before, *New seed* on the song page, and ACE-Step re-renders (the render core used
to drop their `source_id`). A part-redo keeps its window (`window_start_s`, `window_end_s`,
insert-only, migration 0328) so the list can say *Part redone · 0:42–1:10*. The song page's
**Versions** tab lists them with an A/B switch that keeps the playhead and *Keep* (star and add
to Songs); **More** exports MIDI and ABC, a print view of the notation (Save as PDF), and MP3 or
WAV, all on the device. With key, tempo and longer above, all of Y6 is built; it stays 🟡
until YuE2 is measured on the box (Y1).

## 9. Not in this plan

- **Covers from a recording.** M-A-P's cover path transcribes a reference recording into a
  score. Gufo's YuE2 provider takes no `reference_audio`, and the box has no transcription
  model for it.
- **Replacing ACE-Step,** for RPG sets or as the default. Revisit after Y2 if the owner
  prefers YuE2's songs.
- **YuE2 inside ComfyUI.** The ComfyUI wiki lists "native ComfyUI support" with no detail, and
  its figure is a 24 GB CUDA card. Gufo's port is built and benchmarked for this chip.
- **Sound effects.** Gufo's audio-generation capability has a sound-effects route, but YuE2
  doesn't declare it.

## 10. Risks and open questions

| Risk | Handling |
|---|---|
| Two ROCm processes hang the box | Y1's pairing check before anything is offered. The fallback stops ComfyUI while YuE2 is warm. The plan parks if neither works |
| Gufo's media API changes in a release | The image is pinned by digest. The driver's request and job shapes are pinned by tests against recorded responses, so a new digest that changes them fails CI |
| Memory figures off | `coload_gb` starts generous, and Y1 measures before Y2 offers it |
| Non-commercial weights | The Settings row and the catalog note say "CC BY-NC 4.0, personal use". The box is the owner's own |
| Slower than ACE | The tool description and the screen say "about real time". The default stays ACE |
| Open: recommended download | Opt-in until the owner says otherwise |
| Engraved score | Text editing; a read-only abcjs preview in Y3 only if cheap (owner, 2026-12-18) |

## Sources

- Gufo's YuE2 page and server reference, v0.43.0: <https://gufo.blog/docs/0.43.0/models/yue2>,
  `gufo:docs/models/yue2.md`, `gufo:docs/internal/server.md` ("Experimental media routes",
  "Hardware compute queues"), `gufo:src/models/yue2/provider.cpp`,
  `gufo:src/models/yue2/models.lock.json`, `gufo:docs/internal/models/yue2/BENCHMARKS.md`.
- YuE2-3B model card (M-A-P): <https://huggingface.co/M-A-P/YuE2-3B>.
- ComfyUI wiki on YuE2: <https://comfyui-wiki.com/en/models/yue2>.
- ACE-Step 1.5: <https://ace-step.github.io/ace-step-v1.5.github.io>.
- This repo: `docs/plans/MUSIC_GEN_PLAN.md`, `docs/plans/GUFO_ENGINE_PLAN.md` §3,
  `backend/src/jbrain/image_gen/render.py`.
