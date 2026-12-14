# Slideshow videos: stills, slow pans, music and narration, on the box

> **Status:** Scheduled · **Last verified:** 2026-12-14 · **Waves:** S0◻️ S1◻️ S2◻️ S3◻️ S4◻️

The owner wants short videos made on the box from still pictures (2026-12-14). A video can
have one picture or many, slideshow style. Each picture gets a slight, slow pan or zoom, with
music under it. Each still can be timed on its own, so a run of pictures made for a scene
changes with the music: "if we wanted to generate a bunch of images to a scene or something
that changed to music, we could do it easily." Kokoro narration can be spoken over it too
("maybe we should also allow text-to-speech via kokoro narration as well").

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
worker lane, the bar grid is measured instead of trusted, taps snap to the beat, frames are
drawn in one ordered pool instead of chunk-and-concat, and color is tagged BT.709.

## 1. What the owner gets

- **A Slideshow launcher**, the sibling of Images and Music. You pick pictures, put them in
  order, add a track and narration, preview, and render. Each still has its own length,
  motion, focus point and narration line. Renders run in the background and land in a
  library with Play, Download, Share (JShare) and Delete.
- **Timing that follows the music.** A still's length is set in bars (so changes land on the
  bar) or in seconds. You can also tap along while the track plays, and the taps snap to the
  beat. **Spread evenly** splits the track's bars across the stills. **Make music to fit**
  hands the slideshow's length to the Music launcher.
- **Narration.** A still can carry a line, which Kokoro speaks in a chosen voice as the still
  appears. The still holds at least as long as its line, rounded up to whole bars when timed
  to music. The music dips under the voice while it speaks.
- **A fast draft.** A 540p draft renders in seconds to a minute, to check on the phone. The
  final render reruns the same stored spec at full quality.
- **Jerv's `make_slideshow`** makes the same video from chat, shown as a `generated_video`
  card. Together with `generate_image` and `generate_music`, jerv can build a whole scene from
  a description (S4).

Out of scope: motion inside a picture (people moving, water flowing), lip sync, text over the
video, and depth parallax (§8 keeps that as a later option).

## 2. The timeline: one spec, used everywhere

The launcher, jerv and the renderer all share one JSON spec. It is stored with every video,
so **Reuse** rebuilds it exactly. The server checks it with pydantic, and every limit sits
beside the field it bounds.

```json
{
  "aspect": "16:9",
  "size": 1080,
  "draft": false,
  "fit": "cover",
  "audio": {"music_id": "…", "start_bars": 2, "volume": 1.0, "loop": false},
  "voice": "kokoro-bf_emma",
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
  default is 16:9 at 1080, pending §9 Q1. `draft: true` renders at 540 with a fast encode.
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
  - **Spread evenly** is a launcher button (and a jerv argument) that writes per-still
    lengths.
  - Tap-along writes per-still lengths from snapped taps (§5).

  A stored spec is always explicit, one length per still.
- **The bar grid is measured, not trusted.** `generated_music.bpm` is the tempo that was
  requested. ACE-Step treats it as a soft condition, so the real tempo can be about 1% off,
  and a track can open with a lead-in. At 1% off, a cut is about 1.8 s late by minute 3.
  So each track is measured once, the first time a slideshow uses it. The measurement is a
  numpy onset-autocorrelation pass built on `music/loop.py`'s existing `beat_levels`, with no
  new dependency. It stores `measured_bpm`, `downbeat_s` and `beat_confidence`
  on the track (a new `generated_music` migration, with a column grant). `plan_timeline` uses
  the measured grid and falls back to the requested BPM only when confidence is low, saying
  so in the launcher. The same pass makes `bars` work on an uploaded track. S0 checks two
  things on real ACE-Step output: that the tempo holds across a whole track, and which unit
  the BPM counts in for 6/8 (eighths or dotted quarters). The answer is written beside
  `MUSIC_METRES`.
- **Narration** (`say` on a still, up to 400 characters, and `voice` from the Kokoro voices
  `rpg/voice.py` already lists): each line is spoken through the same `tts-stt` call the
  read-aloud and panel notices use (`panel_agent.tts_params`). It starts 0.3 s after its
  still's change. A still's hold is at least its line's length plus 0.6 s. In bars mode the
  hold rounds up to whole bars, and the launcher shows when a line stretched a still.
  Rendered lines are cached as blobs by a hash of (text, voice), so re-timing never
  re-synthesizes. While a line plays, the music is ducked 10 dB with 150 ms ramps. This is
  a volume envelope built from the known spans, not a compressor, so it is exact and
  testable. `POST /api/slideshow/narration` synthesizes one line and returns its length,
  so the launcher can show holds before any render.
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
  `draft`, `status`, `progress`, `error`, `title`, `in_library` and `created_at`.
  INSERT, SELECT and DELETE are granted. A **new** column-level UPDATE grant covers only
  the render's outcome (`status`, `progress`, `error`, `blob_sha256`, `poster_sha256`,
  `duration_s`, `size_bytes`) and the owner's filing (`title`, `in_library`).
  `generated_music` writes its row only when a track is done. This table differs because
  its job lives in the DB.
- **Narration blobs** go in `app.slideshow_narration`, keyed by (text hash, voice), with
  `blob_sha256` and `duration_s`. It is owner-only with its own RLS test.
- **Blobs.** `blob_sha256`, `poster_sha256` and the narration sha are added to
  `BLOB_REFERENCES` in the same PR. The schema test fails CI otherwise. DELETE unlinks a
  blob only once `blob_referenced` is clear. The source shas copied into a spec keep those
  pictures alive while the video exists, and only Delete frees them. The library shows each
  video's size and the library's total.
- **Routes** (`api/slideshow.py`): `jobs` (create), `{id}` (status), `{id}/video` and
  `{id}/poster`, `generated` (library), `PATCH {id}` (title, library), `DELETE {id}`,
  `{id}/share`, `narration` (one line's synthesis), and `uploads` (§5). The video is served
  as `FileResponse(blobs.path_for(sha), media_type="video/mp4")`, as music and SDR
  recordings are. Starlette answers Range requests, so iOS can seek. Share publishes the
  MP4 as a JShare `video` item (`jshare/content.py` already maps `video/mp4`), with the same
  one-link advisory lock music's share uses.

## 5. The launcher (S2, mocks first)

`DESIGN.md` has a new surface start from mocks the owner picks. S2 draws two in
`docs/mocks/slideshow-launcher/`, phone-first:

- **A. Strip over the music.** A filmstrip of stills over the track's waveform, with bar
  lines and each still's span drawn on it. A tap on a still opens its sheet: length (bars or
  seconds), motion, amount, focus (tap the picture), narration line, and the transition in.
- **C. Music first.** Pick the track, then tap along while it plays to lay down the changes,
  then refine as in A.

Common to both:

- **Tabs.** Generate | Library, as on the Music screen. The render card shows frames drawn
  and elapsed time, with **Draft** and **Render** side by side.
- **Tap-along.** Each tap snaps to the nearest beat, bar or 4-bar phrase (the owner picks
  which), because a raw tap lands 50–150 ms late, and 150–250 ms more on Bluetooth audio.
  A one-time latency check (tap along to a click) sets the offset, stored per device.
- **Preview.** Plays the timeline in the browser before any render: CSS transforms over
  1280 px renditions, with only the current and next pictures decoded, plus the real track
  and the cached narration lines. That way timing is fixed by ear for free. The render is
  the source of truth, because the browser's easing won't match it frame for frame.
- **Pictures** come from the Images gallery, a chat, or the phone. Phone photos go through a
  new `POST /api/slideshow/uploads`. It runs the `chat_images` checks and stores each photo
  as a `generated_images` row with `provenance='upload'`, so the gallery's
  `provenance IS NULL` filter keeps uploads out of the gallery, and image tools resolve
  them by id. The migration adds the value wherever `provenance` is validated.
- **Music** comes from the Music library, a chat upload, or **Make music to fit**. That
  opens the Music launcher with the custom length set to the slideshow's length, then
  comes back with the new track selected.
- **Voice** is a picker of the Kokoro voices, with a sample line.

## 6. Jerv (S3 and S4)

- **`make_slideshow`** (S3, `agent/slideshowtools.py`, jerv-only, `web`-class like the other
  making tools) takes the §2 spec, plus `spread_evenly` and `draft`. It enqueues the
  render and waits up to 3 minutes, reporting progress as a tool step. A longer render
  returns the card in its running state, and the card finishes on its own. The result is the
  `generated_video` card: the player with its poster, length, still count and track, plus
  Download, Add to library and Share, with the spec behind a details toggle. The tool's
  description tells jerv four things:
  - Take ids from the results that made them.
  - Use `bars` with a `generate_music` track.
  - Keep narration lines short, since each one sets its still's minimum hold.
  - The tool draws no text.
- **Scene flow** (S4) needs only a prompt and description change, no new engine. Given "a
  one-minute piece about a derelict ship, eight shots, narrated", jerv:
  1. Writes a shot list with lines.
  2. Paints each shot with `generate_image`, in one look.
  3. Composes the track with `generate_music`.
  4. Times the shots from the track's measured bar count, not from `bars_for_seconds`,
     which rounds to whole 4-bar phrases.
  5. Calls `make_slideshow`.

  Eight klein stills and a track take several minutes of GPU time, so the turn runs it as a
  `plan` the owner approves.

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
  - Uploads pass the `chat_images` checks (type sniff, 40 MP bomb guard).
  - An uploaded track is decoded to WAV once, with the `INPUT_PROTOCOLS` guard
    `media.py` uses.
  - Narration text is sent to Kokoro as a query value and never reaches a shell or
    ffmpeg.
- **Resources:** 10 minutes, 200 stills, 40 MP and a 256 KB spec per render. The lane is
  capped at 8 CPUs and 6 GB, and a per-frame timeout bounds each render.
- **Rule 10 (no terminal):** no host step, no `.env` flag and no model download. It ships
  with Ops → Update. A failed render shows its reason in the library. The debug API can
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

## 9. Open questions for the owner

1. **Default shape**: 16:9 landscape (TV, YouTube), or 9:16 portrait (phone)? The plan
   assumes 16:9 at 1080.
2. **Mock pick** for the launcher (S2): A (strip over the music) or C (music first).
3. **Narration voice default**: Vesper's narrator voice (`kokoro-bf_emma`), or the voice
   read-aloud uses?

## 10. Waves

| Wave | What lands | Done when |
|---|---|---|
| **S0** spike | drawing and encoding on a fixed fixture; the beat-grid measurement; `POST /api/debug/slideshow/probe`. Measured on the box: ms per frame (Pillow box resize vs OpenCV), encode fps, pool scaling inside a container, tempo drift across whole ACE-Step tracks, the 6/8 unit, one Kokoro line's latency from the worker | a 60 s, 12-still, bar-timed 1080p video with two narrated stills plays on the owner's phone with no shake on `slight` and changes on the bar; a 10-minute render finishes inside its timeout; numbers recorded here |
| **S1** render path | the spec model, `plan_timeline`, the ordered pool, the audio mix and ducking, narration cache, `generated_videos` + `slideshow_narration` + RLS tests, the grid columns on `generated_music`, the `video-worker` lane and kind filter, routes, JShare | coverage gates met; a render requested through the API on the box lands in the library and seeks on iOS |
| **S2** launcher | two mocks, the owner's pick, the Slideshow screen with Preview, snapped tap-along, the uploads route, Make music to fit, voice picker | the owner makes a narrated slideshow end to end from the PWA |
| **S3** jerv tool | `make_slideshow`, the `generated_video` card, `ASSISTANT.md` and `DESIGN.md` entries | jerv makes a video from chat pictures and a chat track |
| **S4** scene flow | prompt and description guidance for shot lists timed to a generated track, run as a plan | "make a one-minute narrated scene of X" yields eight shots changing on the bar |

S1 depends on S0's numbers (the drawing path, pool size, grid confidence threshold). S2 and
S3 can run in parallel once S1 lands. S4 needs S3.
