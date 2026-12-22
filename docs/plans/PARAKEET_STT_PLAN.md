# Parakeet speech-to-text: a fast English engine beside whisper, switched in Settings

> **Status:** In progress · **Last verified:** 2026-12-21 · **Waves:** P1✅ P2◻️

The owner asked on 2026-12-18 whether whisper should move onto Gufo, then whether a native
speech-to-text model existed that was comparable and fit our needs. The research reply
recommended NVIDIA's Parakeet TDT on the CPU over Gufo's Qwen3-ASR. The owner confirmed English
is all that matters and that per-word confidence must survive, then asked for this plan, the
build, and "a switch on settings to change it between" Parakeet and whisper.

## 1. Why not whisper, and why not Gufo

**Whisper today.** whisper.cpp v1.7.4 with large-v3-turbo (about 1.6 GB), behind llama-swap in
the `tts-stt` container, on the CPU (`WHISPER_GPU=false`, because the iGPU serves the LLM).
Whisper's encoder always processes a fixed 30 s window, so cost does not shrink with the clip:
the room panel measured about 10 s per short utterance, 83% of a conversation turn
(`ROOM_ENDPOINT_PLAN.md` §10.4ca). Its callers rely on per-word timestamps and probabilities
(the transcript view's karaoke and color, captions, the lyric checker).

**Gufo's Qwen3-ASR 1.7B** (gufo.blog, v0.43.0 model page). It serves the same
`/v1/audio/transcriptions` route, about 15x real time on the GPU, and beats whisper large-v3 on
English FLEURS (3.35% WER against 4.08%, Qwen3-ASR technical report). Rejected for now:

- It returns **no timestamps**, so the word view and captions lose their timing.
- It is its own `gufo serve asr` process on ROCm. Two ROCm processes on this chip are the
  suspected cause of the 2026-12-18 hang (`GUFO_ENGINE_PLAN.md` §3, "ComfyUI beside a
  demand-mapped pool"); a third is the wrong direction until that is understood.
- Its NPU mode avoids the GPU at about half speed, but is unmeasured on this box.

**Parakeet TDT 0.6B v2** (`nvidia/parakeet-tdt-0.6b-v2`, CC-BY-4.0). English only, which the
owner confirmed is all that is needed (v3 adds 24 European languages at slightly worse English).
Published figures, not measured here: about 6.05% average WER on the Open ASR leaderboard
against whisper large-v3's 7.44%, better on noisy speech, and about 30x real time on a desktop
CPU through ONNX. Its encoder costs in proportion to the audio. It emits a token and a duration
per step, so word timestamps come from the decoder, and the joint network's softmax gives each
token a probability. The int8 ONNX export is about 650 MB against whisper's 1.6 GB file.

## 2. Decisions

| Decision | Choice |
|---|---|
| Where it runs | Inside `tts-stt`, served by `tts_server.py` on :8801 as `POST /v1/audio/transcriptions`, beside Kokoro and the CED tagger. CPU only: no GPU process, no ROCm, nothing for the LLM engines to contend with. |
| Runtime | onnxruntime and numpy, which Kokoro already brings, plus ffmpeg from the base image to decode any container. No new Python package: the greedy TDT decode is about 60 lines in `deploy/tts-stt/stt_parakeet.py`, modelled on NeMo's greedy decoder. |
| Weights | `istupakov/parakeet-tdt-0.6b-v2-onnx` at one pinned revision, each file checked by SHA-256 in the image build (`Dockerfile.tts-stt`): the int8 encoder and decoder, the NeMo 128-bin mel preprocessor as its own graph, and the vocabulary. Non-fatal like CED: a failed fetch removes `/opt/parakeet` and the route answers 503. |
| Response shape | whisper-server's verbose_json, one segment per chunk, each word as `{word, start, end, probability}`, so the api's one parser (`jbrain.transcribe.parse_transcript`) reads both engines and nothing downstream changes. |
| Confidence | Per token, the softmax probability of the chosen token over the vocabulary; per word, the mean of its tokens, the same fold the whisper path uses. |
| Long recordings | Chunks of at most 120 s (the export refuses more than 400 s, and attention grows with the square of the length), each cut at the quietest 100 ms in the 10 s before the limit so a word is not split. |
| Memory | About 0.7 GB while loaded. Loaded on the first clip and unloaded after 10 idle minutes (`BRAIN_STT_IDLE_UNLOAD_S`), like whisper's llama-swap TTL. One transcription at a time, on 8 threads (`BRAIN_STT_THREADS`), so Kokoro keeps CPU. |
| The switch | One setting, `stt_engine` = `parakeet` (default) or `whisper`, in Settings → Voice → Speech-to-text, through `PUT /api/settings`. No `.env` flag and no restart: the owner has no terminal (CLAUDE.md rule 10). |
| Routing | `jbrain.transcribe.SttRoute`, installed once per process (api lifespan, worker boot), reads the setting with a 5 s TTL like `ActiveEngine`; a flip made through the api expires its own cache at once. Every caller keeps building a `WhisperCppClient`, which consults the route per call, so none of the fourteen call sites changed. |
| Whisper's memory | Picking Parakeet in Settings unloads a loaded whisper through its gateway at once (best effort, 10 s at most; a whisper clip still running is cut off and its caller fails that clip), rather than leaving a loaded whisper to its 5-minute idle unload. With Parakeet on, whisper loads only for a fallback or a non-English clip, and unloads itself after 5 idle minutes as before. |
| Fallback | Any Parakeet failure (unreachable, 503 because the weights are not baked, any error status) falls back to whisper on the same call. A clip whose caller names a language other than English goes to whisper. The switch can never cost the box its transcription. |
| What stays whisper-only | `audio_ctx` (a whisper window trim; Parakeet has no fixed window) is not sent to Parakeet. Language detection: with Parakeet chosen, a clip whose caller names no language (voice notes, video, the radio, the lyric checker) is heard as English and answers `en`; the owner confirmed English is all that matters, and the Settings copy says so. |
| Busy, long and odd clips | One clip at a time, decode included. A clip that finds another running waits at most 2 s (`BRAIN_STT_BUSY_WAIT_S`) and then answers 503, so the api asks whisper at once instead of spending its timeout queued (the room panel cannot wait behind a long voice note). Audio over 30 minutes (`BRAIN_STT_MAX_AUDIO_S`) answers 503 and goes to whisper, which bounds both the decoded audio in RAM and how long one job holds the model. The upload is decoded from a temp file, because an MP4/M4A with its index at the end (common for phone recordings) does not decode from a pipe, and an ffmpeg error is a 503 rather than a silently truncated transcript. |
| GUI gate | The control is the existing Settings card and segmented control, exactly as the Image analysis and Read-aloud cards draw it, so no new surface was mocked. If the owner wants it somewhere else, three mocks come first. |

## 3. Waves

### P1 — the engine, the route and the switch ✅

- `deploy/tts-stt/stt_parakeet.py`: decode, chunk, greedy TDT, words, verbose_json, lazy load
  with idle unload, `/tts/health` fields (`stt_available`, `stt_loaded`, `stt_model`).
- `tts_server.py`: the multipart route (the stdlib MIME parser, since `cgi` is gone in 3.13).
- `Dockerfile.tts-stt`: the pinned, hashed bake.
- Backend: `settings_store.STT_ENGINE_KEY`, `SettingsOut`/`SettingsPatch.stt_engine`,
  `SttRoute`, the routing and fallback in `WhisperCppClient`, installed in `main.py` and
  `worker.py`.
- PWA: the Speech-to-text card.
- Tests: the decoder against a scripted joint network, the word fold, chunking, the route over
  HTTP, the Dockerfile pin, the client's routing and fallback, the settings round trip, and the
  Settings card.
- Checked in a dev container against the real int8 weights (four slow cores): a 10.4 s
  LibriSpeech clip in 1.2 s, a 13 s clip in 1.0 s, and 156 s in 14.4 s across two chunks, with
  correct text and word timings.

Known gaps, left for P2 or later:

- Every caller still gates transcription on `whisper_url` being set (it is on the owner's box).
  A box that never provisioned whisper gets no transcription even though Parakeet is baked; a
  provisioning step that sets it from the PWA, or a gate on the route, closes that (CLAUDE.md
  rule 10).
- Callers that unload whisper through the gateway after a job still do so when Parakeet served
  it: a harmless extra call.
- The multipart form is parsed in memory, so a maximum-size upload (110 MiB) briefly costs
  about 1.5 GB in `tts-stt`; uploads that large are rare (whisper has the same cap).

**The GrowBot (2026-12-21).** Its sidecar called whisper itself, so the creature never got
Parakeet whatever Settings said. `growbot/server/serve.py` now reads the same choice
(`/internal/growbot/stt-engine`) and falls back to whisper per clip; the call log's `stt` rows
carry the engine that answered. A clip that names no language stays on whisper, because his page
leaves it out only on a phone set to another language. To check on the box: the page's noise
guards were tuned on whisper's `avg_logprob` (-0.8 and -1.5), and Parakeet gives no
`no_speech_prob`, so a cough that decodes to "Yeah." could count as a turn.

### P2 — measured on the box ◻️

After Ops → Update rebuilds `tts-stt`:

- `GET /tts/health` (through the debug console) shows `stt_available: true`.
- Time a room-panel turn's STT on Parakeet against the 9.5-10.7 s whisper figure from §10.4ca,
  and a long voice note. Record resident memory with the model loaded.
- Spot-check a few of the owner's own recordings on both engines for word accuracy and how the
  confidence colors look (TDT probabilities run high; if nearly every word is green, a
  calibration such as the token's log-probability margin may be needed).
- Then this plan archives, with any follow-ups (for example dropping whisper's 1.6 GB file if
  it is never chosen) carried to `ROADMAP.md`.
