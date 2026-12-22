# tts-stt — the box's speech service

One always-on container serving the box's **speech I/O**:

- **TTS (`:8801`)** — `tts_server.py`, a stdlib HTTP server that renders read-aloud, holding
  the **Kokoro** model **resident** so a clip renders in ~0.1 s instead of cold-loading the model
  every call (~1.5 s — the old subprocess-per-clip cost). **Kokoro-82M** (`kokoro_onnx`, a natural
  Apache-2.0 engine — one shared onnx model + a voice-styles bin serving many voices) is the sole
  on-box engine; the browser's native Web Speech voice is the only fallback (used when the box
  can't run Kokoro). Kokoro is a **pool of up to `BRAIN_KOKORO_SESSIONS` (3) sessions**, one
  clip at a time each, so a video's narration lines render together instead of queuing behind
  one session. The first session keeps onnxruntime's default threads, so a lone read-aloud clip
  is as fast as before (a render always takes the lowest-numbered idle session); an extra
  session loads only when every session is busy and then stays resident (about 470 MB each,
  measured), takes `BRAIN_KOKORO_THREADS` threads (default: half the logical CPUs over the
  sessions) and doesn't spin. Every render logs one `[tts] timing` line (text cleanup, G2P, wait
  for a session, synthesis and effects in ms, and the audio's length) and returns it as the
  `X-TTS-Timing` header, which the api's narration logs per line; read it with the debug
  console's `GET /logs/tts-stt`. `/tts/health` reports `kokoro_sessions`. Serves `/tts`, `/tts/voices`, `/tts/silence`, `/healthz`, and latches the
  `tts_debug` flag. Reached by the api's authenticated read-aloud proxy (`/api/brain/tts`,
  `/api/brain/voices`) and by the `wall` display's `/tts` forward. `/tts/voices` lists the Kokoro
  English voice roster (ids `kokoro-<voice>` — e.g. `kokoro-af_heart`, `kokoro-am_michael`; the
  American + British v1.0 voices, since read-aloud renders `lang=en-us`), and only when the Kokoro
  weights are baked, so a box without them lists none (read-aloud then falls to browser-native). In
  Settings, the read-aloud engine control is **Kokoro | Native**; picking Kokoro shows a dropdown
  of these voices. An unavailable Kokoro voice degrades to `None` (the device's native voice),
  never a silent wrong voice.
- **Kokoro pronunciation (misaki G2P).** Kokoro phonemizes through **misaki** (`_load_g2p`,
  `trf=False` → the small `en_core_web_sm` spaCy model to bound RAM) with an **espeak fallback**
  for out-of-vocabulary words — better English than espeak alone (POS-based homographs like
  "lead"/"read", `num2words`). misaki is **optional and non-fatal**: if it's not baked (or fails
  to load), the Kokoro path falls back to kokoro-onnx's built-in espeak, so read-aloud never
  breaks. To **fix a specific word**, add it to `KOKORO_LEXICON` in `tts_server.py` — key is the
  lowercased word, value is its **misaki phonemes** (misaki's alphabet, not raw IPA; derive them on
  the box with `python3 -c "from misaki import en, espeak; print(en.G2P(fallback=espeak.EspeakFallback())('the word')[0])"`). Entries are
  emitted as misaki inline overrides `[word](/phonemes/)` and applied only on the misaki path.
  Seeded with `titusville` → `tˈItəsvɪl` ("TIGHT-us-vill") as a worked example — verify a seeded
  entry by ear on the box and re-derive if it drifts.
  **RAM:** misaki + its spaCy model add resident memory on top of Kokoro's ~310 MB — measure with
  `docker stats tts-stt` after a Kokoro render and record it here.
- **Speakable-text normalization.** Before Kokoro phonemizes, `tts_wav`
  runs `_speakable_text` to expand terse symbols/abbreviations an answer writes but a voice should
  speak in full: **degree units** (`94 °F` → "94 degrees Fahrenheit"; also °C/°K and a lone `°`),
  **wind speeds** (`4 mph`/`kph`/`km/h` → "miles/kilometers per hour"), **distance** (`40 mi` →
  "40 miles", gated to a preceding number), **compass points** (the 2-
  and 3-letter codes anywhere — `SSW` → "south southwest"; bare `N/S/E/W` only after "from"/"the"
  so grades/initials aren't mangled), **dates** (`July 10, 2026`/`July 10 2026`/`July 10th` →
  "July tenth, twenty twenty six" — day as an ordinal, year in speech style, which neither engine's
  number reader does on its own), and **US state codes** in the `City, ST` shape (`Cocoa, FL`
  → "Cocoa, Florida") — gated to a comma + Capitalized word so a bare `IN`/`OR`/`ME` is left alone.
  It also **drops a name initial's period** (`Dennis E. Taylor` → `Dennis E Taylor`) so espeak
  doesn't read the `E.` as a sentence end (a long pause); `U.S.` and a lowercase-led sentence end
  are left intact. And it **spells acronyms** as letters (`ORFS` → `O R F S`): a standalone run of
  3-5 uppercase letters, minus a stoplist of said-as-word acronyms (`NASA`), roman numerals (`VII`),
  and emphasis words (`STOP`) in `_SPOKEN_ACRONYMS`; 2-letter runs (`IN`, `AI`, `US`) are left alone
  as too ambiguous to spell. This is plain-text rewriting (engine-agnostic) and is **separate** from
  `KOKORO_LEXICON`, which fixes single-word *phonemes* on the misaki path only. Add a symbol or
  abbreviation by extending the maps at the top of the `_speakable_text` block in `tts_server.py`
  (`_STATE_NAMES`, `_COMPASS`, `_DEGREE_UNITS`, `_SPEED_UNITS`).
  **Two normalizers, by surface.** The **PWA** read-aloud already runs the frontend
  `frontend/src/agent/speakable.js` before it ever calls the box, and that pass verbalizes every
  number (`2026` → "two thousand twenty six") — so the *number-adjacent* rewrites (dates,
  temperature units, the `mi` distance unit) must happen **there**, before the digits are gone;
  they're mirrored in `speakable.js`'s `measuresToWords`. `_speakable_text` here is the effective
  normalizer for the **wall** (whose `mdToPlain` leaves digits intact) and the backstop for any raw
  `/tts` caller; the non-numeric rewrites (compass, state) work for the PWA too because
  `speakable.js` leaves those tokens untouched for the box. Both also speak a **link as its host**
  (`https://www.example.com/long/path?q=1` → "example dot com", bare `example.org/abc` and `www.`
  forms too), an **email** as "user at example dot com", **money shorthand** (`$12k`, `$2.5M`,
  `$3bn`), and a **numeric date with a year** (`3/14/2025` → "March fourteenth, twenty twenty
  five"); `speakable.js` also reads a cue-introduced year as a year ("in 1999" → "nineteen ninety
  nine", while "2026 people" stays a count).
- **NeMo text normalization (`_load_normalizer`).** After those rules, `tts_wav` runs NVIDIA's
  **NeMo text normalizer** (`nemo-text-processing`, Apache-2.0, the deterministic English WFST
  grammars), line by line and sentence by sentence, for the long tail the regexes don't try to cover: `Port St.
  John` → "Port Saint John", `Mt.`, `Dr. Smith`, `Dec. 25th`, money, years, units and
  times. NeMo leaves a street suffix alone, so `_speakable_text` reads `Baker St.`/`Elm Dr.` as
  Street/Drive itself (only when no Capitalized word follows, which leaves `St. John` to NeMo), and
  puts version strings (`0.6.1`, `v1.0`), `#42`, `e.g.`/`i.e.` and snake_case into words first,
  because NeMo reads those badly. The grammars are compiled in the image build into `/opt/nemo-tn` and the
  server only loads NeMo when that cache exists (a runtime compile takes ~40 s); it is optional and
  non-fatal, and `/tts/health` reports `text_normalizer: "nemo" | "regex"`. ~20-200 ms per
  sentence on the CPU, ~100 MB resident, ~560 MB of image (mostly pynini's OpenFst libraries).
- **Versions (checked 2026-12-13).** The py3.12 venv runs **kokoro-onnx 0.6.1**, **misaki 0.9.4**
  (pinned), upstream **phonemizer 3.6.0** (reinstalled last; see the Dockerfile for why), spaCy
  3.8.x with `en_core_web_sm` 3.8.0, and the espeak-ng **1.52** that `espeakng-loader` bundles. The
  weights stay `model-files-v1.0`: Kokoro-82M v1.0 is still the newest English model (v1.1 is
  Chinese-only), and the later release's re-export of it rendered quieter with a longer tail. The
  system-python fallback stays on kokoro-onnx 0.4.7, the last release that installs on Python 3.14.
- **Sound tagger (`POST :8801/tag`).** **CED-tiny** (`mispeech/ced-tiny`, Apache-2.0, 6.7 MB of
  ONNX on the onnxruntime Kokoro already brings) names a 16-bit WAV clip against AudioSet's 527
  everyday sounds and answers `{"tags": [[label, score], …]}`, best first (up to 12, each 0-1,
  none under 0.05). It scores every label at once, so one clip can be both `Speech` and `Dog`. A
  clip longer than the model's 10 s window is tagged in windows and each sound keeps its best
  window's score; 60 s at most is read. About 20 ms per 5 s clip on two CPU threads. The weights
  are baked into the image at `/opt/ced` from one pinned Hugging Face revision, checked by
  SHA-256; without them `/tag` answers 503 and `/tts/health` reports `tagger_available: false`.
  Its only caller is the GrowBot sidecar (`growbot/server/serve.py`), which turns the tags into
  words (`growbot/README.md`).
- **STT, Parakeet (`POST :8801/v1/audio/transcriptions`)** — `stt_parakeet.py`, NVIDIA's
  **Parakeet TDT 0.6B v2** (English, CC-BY-4.0) on the CPU, the box's **default** speech-to-text
  (`docs/plans/PARAKEET_STT_PLAN.md`). The int8 ONNX export (~650 MB) is baked at `/opt/parakeet`
  from one pinned revision, checked by SHA-256; ffmpeg decodes any upload to 16 kHz mono, and
  recordings over 120 s go through in chunks cut at a quiet spot. One clip at a time: a clip that
  finds another running waits 2 s (`BRAIN_STT_BUSY_WAIT_S`) and then answers 503, and audio over
  30 minutes (`BRAIN_STT_MAX_AUDIO_S`) answers 503, so the api uses whisper for both. With
  Parakeet chosen, every clip is heard as English unless its caller names another language.
  Like `/tts` and `/tag` the route has no auth: it is reachable on `internal` and `growbot_lane`
  only, and the one-at-a-time lock and the length cap bound what a caller can make it do. It answers whisper-server's
  verbose_json (per-word `start`/`end` from the TDT decoder, `probability` from the joint
  network's softmax), so the api reads both engines with one parser. Loaded on the first clip,
  unloaded after 10 idle minutes (`BRAIN_STT_IDLE_UNLOAD_S`), one clip at a time on 8 threads
  (`BRAIN_STT_THREADS`). Without the weights it answers 503 and the api uses whisper;
  `/tts/health` reports `stt_available` and `stt_loaded`. Which engine the api uses is the
  owner's **Settings → Voice → Speech-to-text** (Parakeet | Whisper), read per call, and any
  Parakeet failure falls back to whisper on the same call.
- **STT, whisper (`:8080`)** — whisper.cpp behind llama-swap (load-on-demand, idle-unload). The
  api reaches it at `http://tts-stt:8080/v1`; the model + `llama-swap.yaml` config are
  provisioned by `jbrain enable-whisper` (`scripts/whisper-setup.sh`). Whisper is the Settings
  alternative, the fallback, and the engine for a clip whose caller names a non-English language.

## Why colocated + default-on

Read-aloud (Kokoro) must not depend on enabling STT, so both are **default-on** (the old
`whisper` compose profile is gone). The container's entrypoint runs the **Kokoro TTS server in
the foreground** (the always-needed half) and starts **whisper/llama-swap only when its config
exists** — so a fresh box without the whisper model still serves read-aloud instead of
crash-looping. Kokoro is CPU; whisper uses the iGPU (`/dev/dri` + the video/render GIDs).

## Image + layout

`deploy/Dockerfile.tts-stt` builds on the llama-swap Vulkan image (llama-swap + ffmpeg),
compiles whisper.cpp's server, adds Python + `kokoro-onnx` (which pulls `onnxruntime`), and bakes
the **Kokoro-82M** model + voice-styles bin (`kokoro-v1.0.onnx`, `voices-v1.0.bin`, ~340 MB,
fetched with retry) into `/opt/kokoro`. The Kokoro pip install and weight fetch are **loud but
non-fatal** — a transient blip can't abort an otherwise-fine `jbrain update` (a failure prints an
unmistakable `!!!!! [kokoro] …` stderr banner, greppable in the build/`docker logs`, and the box
then serves browser-native only). Adding a Kokoro voice needs no host step: it rides the normal
`docker compose build` in `jbrain update`, then appears as a `kokoro-<voice>` pick in Settings.
Keep the baked Kokoro filenames in step with `tts_server.py`'s `KOKORO_MODEL`/`KOKORO_VOICES_FILE`
(a unit test guards this), and the curated Kokoro voice ids in `CURATED_KOKORO_VOICES`.
`tts_server.py` + `entrypoint.sh` are **bind-mounted** at `/tts` (like the wall's `serve.py`), so
a `jbrain update` picks up code changes with no rebuild; only a voice/base bump rebuilds.

## Env (compose)

`BRAIN_TTS_PORT` (8801) · `BRAIN_KOKORO_DIR` (`/opt/kokoro`, the baked Kokoro model + voices bin) ·
`BRAIN_KOKORO_SESSIONS` (3; most Kokoro sessions held at once, 1 restores the single session;
like the other Kokoro knobs, not passed by `docker-compose.yml` today, so the defaults are what
runs) ·
`BRAIN_KOKORO_THREADS` (threads of each session after the first; default half the logical CPUs
shared between the sessions) ·
`BRAIN_TTS_LEAD_MS` (silence pad on the first clip of a turn) · **`BRAIN_KOKORO_SPEED`** (1.0;
Kokoro read speed — set ~0.9 for a slower, warmer audiobook read) · **`BRAIN_KOKORO_TRAIL_MS`** (0;
silence appended after each Kokoro clip for a beat between sentences).

**Audiobook pacing.** `BRAIN_KOKORO_SPEED` / `BRAIN_KOKORO_TRAIL_MS` (and per-request `/tts?speed=`
/`?trail=`, clamped) tune Kokoro's pacing; both default to **no-op** so *markup* answers are
unchanged. The PWA classifies each turn (`readingProfile`, markup vs prose) and **automatically**
sends a slower speed + inter-clip trail for **prose/stories** while leaving markup answers on the
env default — no user mode. The env vars set the markup/default read; the prose preset lives in
`useReadAloud` (`PROSE_SPEED`/`PROSE_TRAIL_MS`). Dial all of it in by ear after a listen.

**Narrator blends.** `KOKORO_BLENDS` in `tts_server.py` defines custom voices as a **weighted
average of two or more Kokoro voice style vectors** (a timbre no single baked voice gives) — each
appears in the Settings Kokoro list as `kokoro-<key>` ("Kokoro · Narrator"). Seeded with one warm
`narrator` blend (`am_michael` 0.6 + `af_nicole` 0.4); retune the voices/weights or add blends by
ear (weights should sum to ~1; referenced voices must be in `CURATED_KOKORO_VOICES` — a test
guards it). Blending is style-vector math on the resident model, so it needs no extra weights.

Diagnostics: while an owner debug-console token is live the api pushes `tts_debug` here, and
each render logs `[tts] rendering … speaker=N` / `[tts] rendered … in N ms` (failures always
log). Read via `docker logs tts-stt` or the debug console's `GET /api/debug/logs/tts-stt`.
