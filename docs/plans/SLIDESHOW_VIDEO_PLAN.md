# Jerv makes videos: stills, slow pans, music and narration, on the box

> **Status:** Scheduled · **Last verified:** 2026-12-14 · **Waves:** S0◻️ S1◻️ S2◻️ S3◻️

The owner wants short videos made on the box from still pictures (2026-12-14). A video can
have one picture or many, slideshow style. Each picture gets a slight, slow pan or zoom, with
music under it. Each still can be timed on its own, so a run of pictures made for a scene
changes with the music: "if we wanted to generate a bunch of images to a scene or something
that changed to music, we could do it easily." Kokoro narration can be spoken over it too
("maybe we should also allow text-to-speech via kokoro narration as well").

**Jerv directs, not the owner** (2026-12-14): "I don't really want control from the user. I
[want] control from the agent. With minimal prompting from me. Maybe including what images
if I want, but the goal is to basically have a tool that I tell jerv to make the video
with." So there is no launcher and no timeline editor. The owner says "make a video of our
beach week with chill music" or "a one-minute narrated scene of a derelict ship", optionally
with pictures attached, and Jerv decides the shots, the motion, the music, the narration and
the timing. A change is asked for in words ("slower", "drop the narration", "use the third
photo first"), and Jerv renders again from the stored spec.

Generative video was looked at first and set aside. On this box, a 5 s 480p clip from Wan 2.2
or LTX-2.3 takes about 6 to 13 minutes and needs 40 to 60 GB beside the language model. The
owner judged that "not good enough" for now. Nothing in this plan needs the GPU:

- The pictures come from what the box already makes (FLUX.2 [klein]) or from the owner's own
  photos.
- The music comes from ACE-Step (`MUSIC_GEN_PLAN.md`) or an uploaded track.
- The narration comes from Kokoro, which already runs on the `tts-stt` service.
- Pillow draws the motion and ffmpeg encodes. Both are already in the api image.

Reviewed cold on 2026-12-14 by two independent agents, one checking codebase accuracy and one
red-teaming. Their findings are folded in below. The largest changes: renders run on their own
worker lane, the bar grid is measured instead of trusted, frames are
drawn in one ordered pool instead of chunk-and-concat, and color is tagged BT.709.

## 1. What the owner gets

- **One ask in chat, one video back.** Jerv's `make_video` tool takes a brief Jerv writes from
  the owner's words. The brief lists the shots, the music and the narration, and the tool fills
  in whatever is missing:
  - Shots without a picture are painted with klein, in one look.
  - With no track named, music is composed with ACE-Step to the video's length in bars.
  - Narration lines are spoken by Kokoro.
  - The cuts land on the bar.
- **The owner's own pictures and audio, if he wants.** Photos attached in the chat, or named
  from earlier in it, become the shots in the order Jerv picks, unless the owner gives an
  order. An audio file attached in the same message (MP3, M4A, WAV, FLAC, Ogg; the types
  chat attachments already take, up to 100 MB) becomes the soundtrack: "here are these
  images and this MP3, make the video" is one turn. Its length and beat are measured like a
  generated track's (§2), so the shots fit it the same way.
- **The `generated_video` card** in the chat: the player with its poster, the length, the
  shot count and the track, plus Download and Share (a JShare link). The full spec sits
  behind a details toggle, for the curious and for Jerv's next edit. The video also shows in
  the chat's Artifacts panel, beside the pictures and music.
- **Edits by asking.** "Make it 30 seconds", "more motion", "a different voice": Jerv
  rewrites the stored spec and renders again. Pictures and music already made are reused, so a
  re-time takes about a minute, not a repaint.

Out of scope: a launcher or timeline editor (owner, 2026-12-14); motion inside a picture,
lip sync, and text over the video; depth parallax (§8).

## 2. The timeline: one spec, used everywhere

Jerv's tool and the renderer share one JSON spec. It is stored with every video,
so Jerv's next edit starts from exactly what was rendered. The server checks it with pydantic, and every limit sits
beside the field it bounds.

```json
{
  "aspect": "16:9",
  "size": 1080,
  "draft": false,
  "fit": "cover",
  "audio": {"music_id": "…", "start_bars": 2, "volume": 1.0, "loop": false},
  "timing": "bars",
  "default_bars": 4,
  "transition": {"kind": "crossfade", "seconds": 0.8},
  "stills": [
    {"image_id": "…", "bars": 4, "motion": "push_in", "focus": [520, 380], "say": "The ship drifted for a hundred years."},
    {"attachment_id": "…", "session_id": "…", "bars": 8, "motion": "pan_left"},
    {"image_id": "…", "seconds": 3.5, "transition": {"kind": "cut"}}
  ]
}
```

- **Pictures** are named the way the image tools name them. An `image_id` is a
  `generated_images` row, resolved on the owner's session, and an 8-character prefix works.
  An `attachment_id` plus `session_id` is a chat photo, resolved under the chat's attachment
  read context (`chat_images`). At `POST` time each is resolved to its blob sha, and the sha is
  stored in the spec, so a later delete of the picture never breaks a Reuse.
- **aspect / size**: `16:9`, `9:16` or `1:1`. `size` is the short side, 720 or 1080. The
  default is 16:9 at 1080 (owner, 2026-12-14). `draft: true` renders at 540 with a fast encode.
- **fit**: `cover` crops the picture to the frame. `blur` fits the whole picture and fills
  the edges with a blurred, dimmed copy of itself, so a portrait photo can sit in a 16:9
  video.
- **audio** is a `music_id` (a `generated_music` row), an `attachment_id` + `session_id` (an
  uploaded track in a chat), or absent for narration only or silence. In `bars` mode the
  intro is skipped with `start_bars`, so the grid stays on the downbeat. In `seconds` mode
  it is skipped with `start_s`. The music fades out over the last bar, or over the last 2 s
  in seconds mode.
- **timing** is `bars` or `seconds`. Either way, each still may give its own `bars` or
  `seconds`, which overrides `default_bars` / `default_seconds`. There is no separate
  "even" or "cues" mode:
  - `spread_evenly` is a tool argument that writes per-still lengths over the track.

  A stored spec is always explicit, one length per still.
- **The bar grid is measured, not trusted.** `generated_music.bpm` is the tempo that was
  requested. ACE-Step treats it as a soft condition, so the real tempo can be about 1% off,
  and a track can open with a lead-in. At 1% off, a cut is about 1.8 s late by minute 3.
  So each track is measured once, the first time a slideshow uses it. The measurement is a
  numpy onset-autocorrelation pass built on `music/loop.py`'s existing `beat_levels`, with no
  new dependency. It stores `measured_bpm`, `downbeat_s` and `beat_confidence`
  on the track (a new `generated_music` migration, with a column grant). `plan_timeline` uses
  the measured grid and falls back to the requested BPM only when confidence is low, saying
  so in the result. The same pass makes `bars` work on an uploaded track. S0 checks two
  things on real ACE-Step output: that the tempo holds across a whole track, and which unit
  the BPM counts in for 6/8 (eighths or dotted quarters). The answer is written beside
  `MUSIC_METRES`.
- **Narration** (`say` on a still, up to 400 characters; `voice` defaults to the owner's
  read-aloud voice and may name another Kokoro voice from the list `rpg/voice.py` uses): each line is spoken through the same `tts-stt` call the
  read-aloud and panel notices use (`panel_agent.tts_params`). It starts 0.3 s after its
  still's change. A still's hold is at least its line's length plus 0.6 s. In bars mode the
  hold rounds up to whole bars, and the result tells Jerv when a line stretched a still.
  Rendered lines are cached as blobs by a hash of (text, voice), so re-timing never
  re-synthesizes. While a line plays, the music is ducked 10 dB with 150 ms ramps. This is
  a volume envelope built from the known spans, not a compressor, so it is exact and
  testable. `POST /api/slideshow/narration` synthesizes one line and returns its length,
  so Jerv can check holds before a render.
- **motion** per still: `push_in`, `pull_out`, `pan_left`, `pan_right`, `pan_up`,
  `pan_down`, `still`, or `auto`. `auto`, the default, alternates push and pull. **focus** is
  the point the zoom closes on or opens from, on the norm1000 scale `crop_regions` accepts
  (center by default). **amount** is `slight` (scale 1.00→1.06 over the hold, or a pan of
  6% of the frame), `medium` (12%) or `strong` (20%). Motion eases in and out.
- **transition**: `crossfade` (0.2–3 s, default 0.8) or `cut`. A crossfade is centered on
  the change, half before it and half after, so the new picture reads on the downbeat. The
  video fades in from black over 0.5 s, and that fade replaces the first still's incoming
  half. It fades out the same way at the end.
- **The hold rule.** A still's hold must be at least `in/2 + out/2 + 0.5 s`, where `in` and
  `out` are its two transitions, and at least its narration (above). `plan_timeline`
  refuses a spec that breaks this, with the still's number and the shortest hold that
  works. It never clamps silently.
- **Length.** The video runs as long as its stills, up to **10 minutes**. A track longer
  than the stills fades out at the end. A track shorter than the stills is refused unless
  `audio.loop` is set. The loop then repeats a whole-bar cut from `music/loop.py`, so the
  seam lands on the beat.
- **Caps**: 200 stills, 40 MP per source after the existing `chat_images` checks, and 256 KB
  per spec. The 40 MP cap is already `chat_images`' decompression-bomb guard.

## 3. The renderer: `jbrain/video/slideshow.py`

The renderer is a pure function. It takes a resolved spec (pictures as bytes, audio and
narration as files) and returns an MP4. It holds no DB session and calls no model.

- **`plan_timeline(spec, grid, narration_lengths, track_s)`** turns lengths into exact
  frame indexes. It is pure, and the most unit-tested part, because it is where a
  slideshow comes out a beat off. Times stay fractional and are rounded to a frame only at
  the end, as `loop.bar_frames` does, so a 10-minute film doesn't drift. Tests cover:
  1 still, 200 stills, a hold shorter than its fades, narration longer than its bars, an
  odd metre, and a track shorter than the stills with and without loop.
- **Loading.** Each picture is decoded once. Its EXIF orientation is applied, an embedded
  ICC profile is converted to sRGB (`ImageCms`, since phone photos are often Display P3),
  and its mode is normalized to RGB (P, LA, RGBA, CMYK, I;16). It is then kept at about
  1.3× the size the motion needs. HEIC is never decoded here. Safari converts HEIC to JPEG
  on upload, and anything that isn't an image `chat_images` accepts is refused at `POST`
  with a clear error.
- **Drawing.** ffmpeg's `zoompan` moves in whole pixels, so a slow push shakes. Each frame
  is instead `Image.resize(out_size, LANCZOS, box=(x0, y0, x1, y1))`. The box takes
  fractional coordinates, so motion is subpixel, and the downscale is filtered, so fine
  texture doesn't shimmer. A crossfade is `Image.blend` of two such frames. S0 benchmarks
  this against `cv2.warpAffine(INTER_AREA)`. OpenCV is usually several times faster, but
  it would be a new dependency, which rule 8 makes us weigh.
- **One ordered pool, one encoder.** Frames are drawn in a `multiprocessing` pool. Each
  worker gets a global frame index and returns that frame, and an ordered `imap` feeds them
  as raw RGB24 into a single ffmpeg process. There is no chunk-and-concat, so there are no
  joins to glitch, no GOP edges and no audio splits. x264 already uses all the cores. The
  pool is 4 processes, and the lane's memory cap (§4) bounds them.
- **Audio** is mixed once, before the video, into one WAV: the track (trimmed, looped,
  ducked, faded) plus the narration lines at their offsets. ffmpeg muxes that WAV as AAC
  192k.
- **Encoding.** `libx264 -preset medium -crf 20 -pix_fmt yuv420p`, with the RGB→YUV
  conversion and the stream tags set to BT.709 (`scale=out_color_matrix=bt709:out_range=tv`,
  `-colorspace bt709 -color_primaries bt709 -color_trc bt709`). Without them players shift
  hue, because ffmpeg defaults to BT.601 with no tags. `-movflags +faststart` is set. A
  draft uses `-preset veryfast -crf 26` at 540.
- **Inputs.** ffmpeg reads only our own pipe, our own WAV and our own temp files, with
  `media.INPUT_PROTOCOLS` on each input. No owner string is ever an ffmpeg argument.
  Temporary files live in the job's `TemporaryDirectory`, as `media.py` does. Only the
  finished MP4 and the poster JPEG are `put_stream`ed into the BlobStore.
- **Speed**, an estimate until S0 measures it: about 10–25 ms per 1080p frame per core with
  a box resize, so 4 processes draw roughly 150–300 frames a second. x264 medium at 1080p is
  about 60–120 fps on the box, so the encoder sets the pace. A 3-minute video is 5,400
  frames, about 1–1.5 minutes. A draft is a few times faster. The kill timeout is a
  per-frame budget (60 ms × frames + 2 min), not a fixed multiple of the video's length.

## 4. Where it runs, and storage

- **Its own worker lane.** The shared worker runs one job at a time (`worker.py`'s single
  loop). A render there would stop ingest, OCR, triage and the scheduler for minutes, and
  `queue.STALE_LOCK` (10 min) assumes no handler runs that long. So:
  - `claim()` gains an optional kind filter.
  - The main worker skips `render_slideshow`.
  - A second compose service, `video-worker`, runs the same image as
    `python -m jbrain.worker --only render_slideshow`. It is on the internal network that
    reaches `tts-stt`, with `cpus: 8`, `mem_limit: 6g` and a `nice` of 10, so it can never
    starve the box.

  The handler renews `locked_at` from its progress callback, so a long render is never
  reclaimed as stale. One render runs at a time because the lane runs one job at a time.
  More are queued, not refused. The compose change ships with Ops → Update, with no host
  step.
- **A stamped job.** `POST /api/slideshow/jobs` checks the spec, resolves every sha, inserts
  the row as `queued` and enqueues `render_slideshow`. The job is stamped with the owner's
  `principal_id` and a domain code (both halves, per `db/session.narrowed_context`). The
  handler takes the two-argument form, so it reads and writes under that narrowed context,
  and it is registered as an `ActionSpec` in the worker's `build_registry` with an entry in
  `_JOB_ABOUT`.
- **Status is a mirror.** `app.jobs` stays the truth for queued, running, retries and
  backoff. `generated_videos.status` and `progress` (frames drawn ÷ total) are the
  owner-facing copy. The handler writes them through the worker's `progress` callback and
  the row. A bad spec or a missing source raises `PermanentJobError`, so it isn't retried.
  When retries run out, the row is marked `failed` with the reason. The screen polls
  `GET /api/slideshow/{id}` every 2 s.
- **No GPU and no render lock.** A slideshow takes nothing from the language model and
  doesn't hold `ImageRenderService`'s lock, so pictures and music can render while it
  encodes. Kokoro runs on `tts-stt`, as read-aloud does.
- **`app.generated_videos`** (one migration, owner-only RLS, and an isolation test that also
  covers the narrowed owner-scoped context the worker uses). The columns are `id`,
  `blob_sha256` (null until ready), `poster_sha256`, `spec` (jsonb, resolved), `music_id`
  (nullable, `ON DELETE SET NULL`), `width`, `height`, `fps`, `duration_s`, `size_bytes`,
  `draft`, `status`, `progress`, `error`, `title`, `agent_session_id` and `created_at`.
  INSERT, SELECT and DELETE are granted. A **new** column-level UPDATE grant covers only
  the render's outcome (`status`, `progress`, `error`, `blob_sha256`, `poster_sha256`,
  `duration_s`, `size_bytes`) and `title`.
  `generated_music` writes its row only when a track is done. This table differs because
  its job lives in the DB.
- **Narration blobs** go in `app.slideshow_narration`, keyed by (text hash, voice), with
  `blob_sha256` and `duration_s`. It is owner-only with its own RLS test.
- **Blobs.** `blob_sha256`, `poster_sha256` and the narration sha are added to
  `BLOB_REFERENCES` in the same PR. The schema test fails CI otherwise. DELETE unlinks a
  blob only once `blob_referenced` is clear. The source shas copied into a spec keep those
  pictures alive while the video exists, and only Delete frees them. The card shows each
  video's size.
- **Routes** (`api/slideshow.py`): `jobs` (create), `{id}` (status), `{id}/video` and
  `{id}/poster`, `DELETE {id}`,
  `{id}/share` and `narration` (one line's synthesis). The video is served
  as `FileResponse(blobs.path_for(sha), media_type="video/mp4")`, as music and SDR
  recordings are. Starlette answers Range requests, so iOS can seek. Share publishes the
  MP4 as a JShare `video` item (`jshare/content.py` already maps `video/mp4`), with the same
  one-link advisory lock music's share uses.

## 5. No launcher

There is no Slideshow screen (owner, 2026-12-14). The mocks drawn earlier that day were
withdrawn. Everything the owner sees is the chat card (§6). Owner photos reach the tool as
chat attachments, so no separate upload route is needed.

## 6. Jerv: `make_video` (S2) and the director rules (S3)

- **`make_video`** (`agent/videomaketools.py`, jerv-only, `web`-class like the other making
  tools) takes the §2 spec. In place of an image id, a still may carry a `paint` prompt, and
  in place of a `music_id` the audio may carry a `compose` style. The tool works in four steps:
  1. **Gathers.** Resolves the owner's pictures. Paints each `paint` shot through
     `ImageRenderService` at the 16:9 preset, with one seed family so the set shares a look.
     Composes the track sized to the total bars (`generate_music`'s render path, the
     refusal-not-eviction rule intact). The GPU steps hold the render lock one at a time, as
     today, and each made picture and the track are stored as ordinary chat rows, so an edit
     reuses them.
  2. **Measures.** Takes the track's length and beat grid (`duration_s`, and the measured
     tempo and downbeat of §2) and the narration lengths, then fits the holds to the track.
     When the brief gives no lengths, which is the usual case, the shots share the track's
     whole bars (after any intro skip), weighted toward shots with narration. The last shot
     then ends on the track's last bar and nothing is cut off or left silent. Every hold is
     whole bars and at least its line.
  3. **Renders.** Enqueues the §4 job, waits up to 3 minutes and reports progress as a tool
     step (painting 3 of 8, composing, drawing frames). A longer render returns the card
     running, and it finishes on its own.
  4. **Answers.** Returns the card and a short text result: the length, shots, bar grid
     (measured or not), any still a line stretched, and the spec id for edits.

  `source_video_id` plus changes renders an edit from a stored spec. `plan_only: true`
  stops after step 2 and returns the fitted timeline (track length, bars, each shot's hold
  in bars and seconds, any line that stretched a shot) without rendering, so Jerv can check
  or adjust the lengths before it spends a render. `generate_music`'s result and a
  `generated_music` id's lookup already carry the track's length; the result now adds the
  measured bar count too.
- **Director rules** (S3, in the tool's description and Jerv's prompt, `agent-jerv-vNN`):
  how Jerv turns a short ask into a good spec without asking questions back.
  - **Shots.** About one shot per 4 bars at 80–120 BPM. More shots for an upbeat
    piece, fewer and longer for a calm one. Eight shots for a minute is the default.
  - **Motion.** `auto` alternation, `slight`, with `focus` on the subject when Jerv can
    see the picture.
  - **Pictures.** The owner's photos keep their order unless the brief says otherwise.
    Painted shots share a style line, so they look like one film.
  - **Music.** A style that suits the subject, instrumental. Used as given when the owner
    named a track.
  - **Narration.** Only when asked or when the brief is a story. One short line per shot
    at most, in the owner's read-aloud voice.
  - **Length.** The track's length when one is named, else 60 s, and never over 3 minutes without the owner saying so.
  - **Cost.** Say up front when painting and composing will take several minutes of GPU
    time. Never ask a question back that a sensible default answers.
- **Model.** Jerv's chat model writes the spec. A text-only route works, because the tool
  takes ids and prompts, not pixels. On a seeing model, Jerv looks at the owner's photos to
  choose order and focus.

## 7. Security and the non-negotiables

- **Rule 1** doesn't apply: no LLM call. Kokoro is reached through the existing TTS
  call, not a provider SDK.
- **Rule 2:** pictures, tracks, narration lines and outputs are read and written through
  the BlobStore. Only the job's own scratch lives in a `TemporaryDirectory`, as in
  `media.py`.
- **Rule 3:** `generated_videos` and `slideshow_narration` are owner-only, each with an
  isolation test. Picture and track ids are resolved on the owner's session, so a spec
  can't name another principal's picture. A chat attachment is resolved only under its own
  chat's read context. The worker runs on the job's narrowed stamp, never `SYSTEM_CTX`.
- **Untrusted input:**
  - Owner photos arrive as chat attachments and pass the `chat_images` checks (type sniff, 40 MP bomb guard).
  - An uploaded track is decoded to WAV once, with the `INPUT_PROTOCOLS` guard
    `media.py` uses.
  - Narration text is sent to Kokoro as a query value and never reaches a shell or
    ffmpeg.
- **Resources:** 10 minutes, 200 stills, 40 MP and a 256 KB spec per render. The lane is
  capped at 8 CPUs and 6 GB, and a per-frame timeout bounds each render.
- **Rule 10 (no terminal):** no host step, no `.env` flag and no model download. It ships
  with Ops → Update. A failed render shows its reason on the card. The debug API can
  read the job (`GET /api/debug/jobs/{job_id}`), and a new
  `POST /api/debug/slideshow/probe` renders a fixed fixture and reports frame time, encode
  fps and the measured beat grid, following the image probe (`api/debug_image.py`).
- **Rule 8:** no new dependency unless S0 picks OpenCV. Pillow, numpy and ffmpeg are
  already present. If the multiprocessing pool or OpenCV changes setup, the change
  updates `scripts/dev-setup.sh` in the same PR.

## 8. Later, not now

- **Depth parallax** ("2.5D"): Depth Anything V2 Small splits a still into layers, and a push
  moves near layers more than far ones. It would be a new motion choice on the same
  renderer.
- **Titles and captions** over the video, through `render_html` frames.
- **Living stills** from LTX-2.3 or Wan 2.2, if a later model gets a clip under about a
  minute on this box. A still would then be a short clip on the same timeline.

## 9. Settled with the owner

- 16:9 is the default shape (2026-12-14).
- Narration defaults to the owner's read-aloud voice, the one Settings picks for the PWA and
  the panel notices use (2026-12-14). Jerv names another Kokoro voice only when asked.
- Jerv directs, with no launcher (2026-12-14).
- Several photos arrive in one turn. The composer's picker takes several files, and a turn
  carries up to `MAX_ATTACHMENTS_PER_TURN` (10, `agent/attachment_content.py`) attachments,
  so four photos in one message work today (checked 2026-12-14). An attached audio file
  (`audio/mpeg`, `audio/mp4`, `audio/wav`, `audio/flac`, `audio/ogg` and more) rides the
  same turn and is the soundtrack (owner, 2026-12-14).

## 10. Waves

| Wave | What lands | Done when |
|---|---|---|
| **S0** spike | drawing and encoding on a fixed fixture; the beat-grid measurement; `POST /api/debug/slideshow/probe`. Measured on the box: ms per frame (Pillow box resize vs OpenCV), encode fps, pool scaling inside a container, tempo drift across whole ACE-Step tracks, the 6/8 unit, one Kokoro line's latency from the worker | a 60 s, 12-still, bar-timed 1080p video with two narrated stills plays on the owner's phone with no shake on `slight` and changes on the bar; a 10-minute render finishes inside its timeout; numbers recorded here |
| **S1** render path | the spec model, `plan_timeline`, the ordered pool, the audio mix and ducking, narration cache, `generated_videos` + `slideshow_narration` + RLS tests, the grid columns on `generated_music`, the `video-worker` lane and kind filter, routes, JShare | coverage gates met; a render requested through the API on the box seeks on iOS |
| **S2** `make_video` | the tool's gather/measure/render/answer path, painting and composing missing parts, edits from a stored spec, the `generated_video` card and its Artifacts-panel tile, `ASSISTANT.md` and `DESIGN.md` entries | "make a video of these photos with chill music" in chat yields a card with a video that changes on the bar |
| **S3** director rules | the description and prompt rules of §6, tuned on a handful of real asks through the debug console's agent turn | "make a one-minute narrated scene of a derelict ship" yields eight consistent shots, a fitting track and narration, with no question back |

S1 depends on S0's numbers. S2 needs S1. S3 needs S2.
