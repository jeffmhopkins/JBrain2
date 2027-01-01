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
- **Qwen3-TTS (opt-in, beside Kokoro).** When Settings → Models → Catalog → Qwen3-TTS is
  downloaded, `deploy/gufo-tts-service.sh` starts the `gufo-tts` service (Gufo's speech server
  behind llama-swap, on the gatewayless `speech` network), and `/tts/voices` adds its nine
  speakers as `qwen3-<speaker>`, on the GPU. A `qwen3-npu-<speaker>` id, or a clone's `npu` flag,
  saved while the XDNA NPU was offered is spoken on the GPU: the NPU needs the IOMMU on, which
  slows the chat model, so it was dropped (owner, 2026-12-31). The
  list follows whether `BRAIN_QWEN_TTS_URL` answers (`/health`, cached 30 s), and `/tts/health`
  reports `qwen_tts`. A Qwen3 render gets the same text cleanup, effects and padding as Kokoro,
  but not `KOKORO_LEXICON` (it takes text, not phonemes) or the speed control (Gufo supports
  1.0 only). Its timing line carries `engine=qwen3-tts` and `qwen_ms`; a failed render
  logs why and speaks with Kokoro's default voice (`fallback=kokoro`), so read-aloud never goes
  quiet. The first render after 10 idle minutes loads the model again (about 2 s upstream).
- **Streamed Qwen3 (`/tts?stream=1`, or `"stream": true` on `/tts/clone`).** A Qwen3 voice with
  no effect answers as Gufo renders: a chunked WAV whose header says the size is unknown, then the
  lead, Gufo's 24 kHz PCM as it comes, and the trail. Read-aloud plays it on Web Audio as it lands,
  so speech starts on the first frames instead of after the whole clip. A start that fails still
  speaks with Kokoro, as one whole WAV; an effect, or any other voice, is one whole WAV as before.
  The timing header carries `stream=1` and `first_ms`; the full line is logged when the clip ends.
- **Cloned voices (Qwen3-TTS Base).** `POST /tts/clone` takes JSON `{text, npu, reference_audio,
  reference_text, lead?, trail?, pitch?, chorus?, robot?}`: a base64 WAV of the voice (at most
  30 s and 2 MiB of base64; the api keeps at most 1.5 MB) and what is said in it. It renders on `qwen3-tts-base` or
  `qwen3-tts-base-npu` with the same cleanup, effects, padding and Kokoro fallback as the named
  voices. The api keeps the recordings (`app.voice_clones`, owner-only) and sends one with each
  clip; this service stores nothing.
- **Designed voices (Qwen3-TTS VoiceDesign).** `POST /tts/design` takes JSON `{description,
  text}` (at most 500 and 600 characters) and answers `text` in a voice `qwen3-tts-design` makes
  from the description, as a 24 kHz mono 16-bit WAV with no padding, or 503 (never Kokoro: a
  sample in another voice would be saved as the design). VoiceDesign invents the voice afresh on
  every render, so read-aloud never speaks with it: the owner keeps one sample as a cloned voice,
  and Base speaks in that.
- **Kokoro pronunciation (misaki G2P).** Kokoro phonemizes through **misaki** (`_load_g2p`,
  `trf=False` → the small `en_core_web_sm` spaCy model to bound RAM) with an **espeak fallback**
  for out-of-vocabulary words — better English than espeak alone (POS-based homographs like
  "lead"/"read", `num2words`). misaki is **optional and non-fatal**: if it's not baked (or fails
  to load), the Kokoro path falls back to kokoro-onnx's built-in espeak, so read-aloud never
  breaks. When it falls back, `/tts/health`'s `load_errors.g2p` says why (and `load_errors.text_normalizer`
  for NeMo), readable from the debug token's `GET /tts/voices`. torch is pinned below 2.16 in the image,
  which removed the `torch.jit.script` spaCy calls. To **fix a specific word**, add it to `KOKORO_LEXICON` in `tts_server.py` — key is the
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
- **Mouth cues (`POST :8801/mouth`).** Takes a narration line's WAV (the body) and its words
  (`?text=`) and answers `{"cues": [{start, end, value}, …]}`, each value a mouth shape A-H or X
  (rest), for a talking puppet (`docs/plans/PUPPETS_PLAN.md`). A line with words is timed by the
  **speech-sound aligner** (`sadda-speech/wav2vec2-espeak-ctc`, Apache-2.0): espeak-ng's
  phonemes of the words are placed in the audio at 20 ms, about three times faster than real
  time on two threads (a line over 30 s goes to Rhubarb). It is baked at `/opt/aligner`, upcast from the pinned fp16 to fp32 (about
  1.3 GB), loaded on first use and let go after five idle minutes; `/tts/health` reports
  `aligner_available`. Otherwise **Rhubarb Lip Sync** (MIT, v1.14) reads the line: about 0.6 s
  of CPU per second of speech, one clip at a time on two threads, the binary and its `res`
  model baked at `/opt/rhubarb` from the pinned release, checked by SHA-256. Without either,
  `/mouth` answers 503 and narration is saved without cues. Its only caller is the video
  narration (`backend/src/jbrain/video/narration.py`).
- **Cutout (`POST :8801/matte`).** **BiRefNet-lite** (`onnx-community/BiRefNet_lite-ONNX`, MIT,
  224 MB of ONNX) takes a painted puppet's face as 1024×1024 raw RGB bytes and answers as many
  bytes of coverage (0-255, one a pixel), so the puppet is cut out without a painted green
  screen (`docs/plans/PUPPETS_PLAN.md` P4). About 10 s on four CPU threads, one face at a time,
  in a process of its own (`matte_run.py`) because a run peaks near 7 GB and exiting gives it back.
  Baked at `/opt/birefnet` from one pinned revision, checked by SHA-256; without it `/matte`
  answers 503, `/tts/health` reports `matte_available: false`, and a painted puppet falls back to
  the screen. Its only caller is `backend/src/jbrain/video/puppet_picture.py`.
- **Voiceprints (`POST :8801/voiceprint`).** **CAM++** (`voiceprint.py`; 3D-Speaker's
  `iic/speech_campplus_sv_en_voxceleb_16k`, Apache-2.0, 29.6 MB of ONNX on the same onnxruntime)
  turns a 16-bit WAV clip into `{"voiceprint": [512 floats, unit length], "seconds": s}`, so the
  GrowBot knows a family voice (`docs/plans/VOICE_ID_PLAN.md`). Its 80-bin Kaldi filterbank
  features are computed in numpy, matching torchaudio's `kaldi.fbank` (the test pins them cell by
  cell). Two CPU threads; about 45 ms for 4 s of speech, and at most 20 s of a clip is read. Under
  a second of audio, or not a WAV, answers 422; no model, 503 (`/tts/health`
  `voiceprint_available`). Baked at `/opt/campp` from one pinned revision, checked by SHA-256;
  callers are the GrowBot sidecar (each speech clip, beside Parakeet) and the api (a line read
  into the Voices tab). Nothing is kept here.
- **Who spoke when (`POST :8801/voiceturns`).** The same CAM++ over a clip in 1.5 s windows
  every 0.5 s (`voiceprint.turns`): where the voice changes, each stretch's voice, and one print
  per voice, each with the tagger's man / woman / child guess from its own stretches
  (`{"voices": [{"voiceprint", "kind"}], "turns": [{"start", "end", "voice"}], "seconds"}`).
  Under 4 s is one turn of one voice; only the first 30 s is split; 422 / 503 as `/voiceprint`.
  About 30 ms per second of audio. The GrowBot sidecar calls it for clips of 4 to 30 s
  (`docs/plans/VOICE_ID_PLAN.md` "V2b").
- **STT, Parakeet (`POST :8801/v1/audio/transcriptions`)** — `stt_parakeet.py`, NVIDIA's
  **Parakeet TDT 0.6B v2** (English, CC-BY-4.0) on the CPU, the box's **only** speech-to-text
  (`docs/plans/PARAKEET_STT_PLAN.md`; whisper.cpp was retired). The int8 ONNX export (~650 MB) is
  baked at `/opt/parakeet` from one pinned revision, checked by SHA-256; ffmpeg decodes any upload
  to 16 kHz mono (kept as int16), and recordings over 120 s go through in chunks cut at a quiet
  spot. The model runs one chunk at a time, handed out in arrival order, so a short clip that
  arrives during a long recording runs at the next chunk boundary rather than after the whole
  recording; a clip waits at most 15 minutes per chunk (`BRAIN_STT_WAIT_S`) before a 503. Memory is
  bounded by decoded length, not upload size: an upload of at most 4 MB takes one of four short
  slots and decodes at most 20 minutes (longer, it is heard as a long recording), long recordings
  share two slots, a slot busy for 30 s is a 503, ffmpeg opens only the uploaded file, and audio over 3 hours (`BRAIN_STT_MAX_AUDIO_S`) answers 503. Every
  clip is heard as English, whatever language its caller names. Like `/tts` and `/tag` the route
  has no auth: it is reachable on `internal` and `growbot_lane` only, and the wait, the decode
  limit and the length cap bound what a caller can make it do. It answers OpenAI's verbose_json
  (per-word `start`/`end` from the TDT decoder, `probability` from the joint network's softmax).
  Loaded on the first clip, unloaded after 10 idle minutes (`BRAIN_STT_IDLE_UNLOAD_S`), on 8
  threads (`BRAIN_STT_THREADS`). Without the weights it answers 503 and the box has no
  transcription until a build bakes them; `/tts/health` reports `stt_available` and `stt_loaded`.
  The api's URL for it is `BRAIN_TTS_URL` + `/v1`, so it needs no setting of its own.

## Why colocated + default-on

Read-aloud, transcription, the sound tagger and the voiceprints are all small CPU models with no provisioning
step, so one default-on container serves them, and the owner never has to enable anything.
Nothing in it touches the GPU, so it has no `/dev/dri` and no GPU group.

## Image + layout

`deploy/Dockerfile.tts-stt` builds on the llama-swap Vulkan image for its ffmpeg and distro
(nothing of llama-swap runs), adds Python + `kokoro-onnx` (which pulls `onnxruntime`), and bakes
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
