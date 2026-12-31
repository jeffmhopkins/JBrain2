# HTML video: Jerv writes the video as an animated page, the box renders it to MP4

> **Status:** In progress · **Last verified:** 2026-12-31 (a puppet speaks narration in its own voice, `video_assets voice_of`, §Narration bullet; prior: `check_video presenter` puts the puppet on a hand-written draft too, §V2 `check_video`; prior: a reviewer helper jerv hands a render or an attached video watches it with `watch_video`, within its crew's reach, §Watching a video; prior: a `puppet` recipe and a `presenter` on slideshow, parallax and chart_story, from `PUPPETS_PLAN.md`, §V2 `make_video`; prior: slideshow and parallax take `motion="pan"`, a slide with no zoom, and `crossfade_s`, each blend's length up to 8 s, and make_video tells Jerv to use them for slow music instead of a page by hand, §V2 `make_video`; prior: a narration over a minute of predicted speech is spoken in the background, its manifest saved when it lands and handed over on the next `video_assets`, and the chat's `wait` ends on it, §Narration bullet; prior: a span splices only into a video of the same page, with the same root look, §Span renders; prior: a vignette, grain or grade can go on one layer, such as the background shots, as a static JBFX overlay inside it, each with a 0-1 strength, and data-finish's grade takes a strength, §Finish at the encode; prior: a revision that changed only part of a page renders that span alone and splices it into the earlier full-quality video, or as a draft is a short clip of it, §Span renders; prior: a page's grade, grain and vignette are its root's `data-finish`, applied by FFmpeg in each worker's encoder and on check_video's stills instead of drawn in the page, §Finish at the encode; prior: a draft follows its pad file, its one copy: edits are saved there, `check_video draft_id` alone reads it again, make_video refuses a draft whose file moved on, and read_video names the file it wrote, §V2 `check_video`; a made video's `video_status` names what cheap automatic checks found (silent, loud, length, black ends) and asks Jerv to watch it before saying it is done, §V2 `make_video`; prior: JBFX names what it could not do: an unknown option (checked against each helper's keys, with the nearest name), look, style, kind, transition, gl cut, param or color, a second look on a shot, a lost WebGL context, each once in `JBFX.issues` and on the console, and `check_video` lists them under `JBFX issues`; the JBFX catalog left the every-turn `check_video` text for `check_video reference=true`, §V2 `check_video`; prior: a queued render waits while the one ahead makes progress, not a flat 10 minutes; a busy job nothing follows is dropped at the next start; a page over 900 s or with an odd side is refused at the check; one root reader for every quoting, §V1 hardening; prior: each capture worker has its own encoder and 8 workers are the default, §Render speed; prior: narration speaks three lines at once on a pool of Kokoro sessions and logs where each line's time went, §Narration bullet; prior: the live card's stills are asked again while the sidecar's check slot is busy, and a project up to 512 MB gets them; prior: the mix is measured and automatic, `AUDIO_MIXING_PLAN.md`, §4 Mixing; prior: the page check adds `hyperframes check`'s load of the page in Chrome to lint, so a page whose script throws comes back with a `page_error` instead of passing clean, §V2 `check_video`; prior: `stop_video` ends a render Jerv no longer wants, a stale page or the owner's ask, freeing the renderer and keeping the row failed as stopped, §V2; prior: a draft is the same page painted a third the size each way, in about 40% of the time, for review before the full render, §V2 `make_video`; prior: `check_video` sets no count of revisions, drafts or stills, §5; prior: make_video returns as the render starts and `video_status` checks it, the card keeps the live view, §V2 `make_video`; prior: a video takes up to 200 pictures, was 40, and 256 assets in all, §V2 `video_assets`; prior: the live render card shows the frames as they render, §V2 `make_video`; a crossfade holds the outgoing shot opaque under the incoming one) · **Waves:** V0✅ V1✅ V2✅ V3◻️

The owner wants Jerv to make videos from a short ask in chat (2026-12-14). Jerv is in
control and the owner prompts as little as possible: "here are these images and this MP3,
make the video". The first idea was a slideshow of still pictures with slow pans, music and
Kokoro narration. Then the owner widened it:

> "We should have a video HTML renderer. And then we can just have the agent draw it in
> HTML/svg including the animation. And then when we export we use the HTML renderer to do
> frame by frame … and record the video that way. This enables it to do all sorts of really
> cool things since it has HTML and image embedding ability."

And then: "route audio as an HTML source so that we can do cool visualizations based on
spectrum and audio reactivity."

The slideshow is now one recipe among several: titles, captions, lyric videos, charts,
layered parallax and spectrum visualizers. Nothing here needs the GPU. Generative video
(Wan 2.2, LTX-2.3) was looked at first and set aside, because a 5 s clip takes about 6 to 13
minutes on this box (owner: "not good enough").

Two independent agents reviewed this plan cold on 2026-12-14, one checking codebase accuracy
and one red-teaming. Their findings are folded in below. The largest changes they drove:

- The common ask writes no HTML at all. Parameterised recipes cover it (§5).
- Drafts are stored by id and edited by find-and-replace, so the model never writes a page
  twice.
- The network fence rests on `internal: true`, with HyperFrames' own flags as a second layer
  only.
- Fonts and GSAP are baked in offline.
- Scratch lives on a capped disk volume, not tmpfs.
- The audio analysis parameters were corrected.

## 1. Decisions already made with the owner

- **Jerv directs.** There is no launcher, mock or timeline editor. The owner sees a chat card
  and asks for edits in words.
- **16:9 by default**, at 1920×1080 and 30 fps. 9:16 and 1:1 are available when asked
  ("for my phone", "square").
- **Narration in the owner's read-aloud voice.** That is the whole voice from
  `panel_agent.owner_voice` (Kokoro voice, speed, pitch, effects, pronunciation lexicon),
  spoken through `tts_params` as panel notices already are. A per-line override changes only
  the voice name. A puppet speaks in its own voice: `video_assets voice_of` speaks the lines in
  that puppet's voice and speed, each line records the voice it was spoken in, and a presenter
  or the `puppet` recipe refuses lines spoken in another (owner, 2026-12-31: "Puppets should
  always use their own voice"). Other lines speak in the owner's video narrator when one is
  picked (Settings → Voice, `video_narrator_voice`), plainly, without read-aloud's speed and
  effects, which were set for read-aloud's own voice. Three lines speak at once (`narration.CONCURRENT_LINES`), each on its own
  Kokoro session in `tts-stt`, and each line logs the service's phase times
  (`narration.line_spoken`). Speech is CPU work, and a 40-line news script held the turn for
  minutes (owner, 2026-12-24), so a script predicted at over a minute of speech
  (`videoassettools.BACKGROUND_SPEECH_S`, from about 16 characters a second, measured on
  kokoro-v1.0) is spoken in the background (`agent/narrationjobs.py`). The call returns at
  once, the manifest is saved when the last line lands, the chat's `wait` ends then, and the
  next `video_assets` call hands it over. While it speaks, a gathering call and `make_video`
  are refused (a video rendered then would lack the narration it is for), and
  `stop_narration` drops it.
- **The owner's attachments are the raw material.** One message can carry photos, audio files
  (MP3, M4A, WAV, FLAC, Ogg, up to 100 MB each) and short video clips. A turn takes up to 10
  attachments (`MAX_ATTACHMENTS_PER_TURN`, `agent/attachment_content.py`), so four photos and a
  track in one message already works.
- **Fit to the music.** When there is a track, Jerv knows its exact length and beat times
  before it places a single cue. Cuts land on the beat or bar, and the video ends with the
  music.
- **Audio is data the page can read**, frame by frame, for audio-reactive visuals (§4).

## 2. Adopt, don't build: HyperFrames

[HyperFrames](https://github.com/heygen-com/hyperframes) (HeyGen, Apache 2.0) is an
HTML-to-MP4 renderer built for agents, and it is the owner's idea already built. Its first
release was in March 2026. It is at v0.10.44 as of 2026-12-14 and ships about one release a
day.

- **It never plays the page.** For each frame it sets a virtual clock and seeks every
  animation to that exact time:
  - GSAP timelines, CSS animations, Web Animations, Lottie and Anime.js have seek adapters.
  - Three.js and canvas redraw from a time event.
  - On Linux it captures through Chrome's `HeadlessExperimental.beginFrame`.

  FFmpeg encodes the frames.
- **Media is declared, not played.**
  - Audio and video elements carry `data-start`, `data-duration`, `data-media-start`,
    `data-volume` and fades.
  - HyperFrames mixes every audio track into one soundtrack with FFmpeg, and pre-extracts
    video frames.
  - Voiceover ducking is native: `data-audio-group="voiceover"` on narration and
    `data-fx-carve` on the music bed.
- **Parallel.** Each worker is its own Chrome. An outside analysis measured 6 s of 1080p30 in
  8.7 s with 1 worker and 3.6 s with 4, on an Apple M5 Pro. Our estimate for this box is
  0.5 to 1.5 minutes per minute of video. V0 measures it, along with tokens per second for
  Jerv while a render runs.
- **It checks itself.** `hyperframes lint --json` reports structural mistakes.
  `hyperframes check --snapshots --at …` renders chosen moments as stills.
- **Limits we design around:**
  - Timers and `Math.random` aren't virtualized, so the authoring rules forbid them and
    lint flags them.
  - The worker count changes a few pixels between renders, so it is fixed per box.
  - Seek cost grows with the number of tweens on long compositions, so V0 measures a
    10-minute page before that cap stands.
- **Pinning.** One exact npm version with its lockfile, and the Chrome for Testing
  headless-shell build that version pins. The current pin is 158; `htmlrender` is on 156, so
  `videorender` gets its own entry in `deploy/chrome/`. Updates are deliberate, never
  automatic: about monthly, gated on the V0 probe passing on the box.
- **GSAP's license.** HyperFrames' timelines use GSAP, which is under GreenSock's Standard
  "No Charge" license. That is free, including commercially, but it isn't open source, and it
  forbids building a no-code visual animation tool that competes with Webflow. Making our own
  videos, and sharing them through JShare, is fine. JBrain2 must not expose a general visual
  animation builder. The exact GSAP version the CLI pins is vendored together with its license
  file.

The alternatives:
- **Remotion** is React-first and charges companies.
- **Our own seek-and-screenshot loop** on the `htmlrender` sidecar would re-implement the
  adapters, media mixing and worker pool.

**V0 is the gate.** If HyperFrames can't run fenced and offline on this box, the fallback is
that own loop on Playwright, with CSS, WAAPI and SVG seeking only. Everything after §3 stays
the same.

## 3. The `videorender` sidecar

A new stock compose service, `deploy/Dockerfile.videorender` plus
`deploy/videorender/server.py`. It has no profile, so Ops → Update builds and starts it with
no terminal step.

**What the image contains**
- **Base.** The same Playwright Noble base `htmlrender` uses, for Chrome's roughly 80 runtime
  libraries. Bundled engines are removed, as there.
- **Tools.** Node 22.19 or later, the pinned CLI via `npm ci` with Puppeteer's browser
  download disabled, FFmpeg, and the pinned headless shell (`HYPERFRAMES_BROWSER_PATH`).
- **Offline by construction.**
  - A font set (Noto Sans, Serif, Mono and a few display faces) is installed.
  - HyperFrames' font cache is seeded at build time into a read-only directory baked into
    the image (`HYPERFRAMES_FONT_CACHE_DIR`), so no Google Fonts fetch is ever attempted.
  - GSAP is served from a loopback mirror inside the container
    (`HYPERFRAMES_GSAP_BASE_URL`).
  - `HYPERFRAMES_NO_TELEMETRY=1`, `DO_NOT_TRACK=1`, `HYPERFRAMES_NO_UPDATE_CHECK=1`,
    `HYPERFRAMES_SKIP_SKILLS=1`, `HYPERFRAMES_NO_OPTIONAL_INSTALL=1` and
    `HYPERFRAMES_NO_CAPTURE_DOTENV=1`.
- **Health.** A Dockerfile `HEALTHCHECK` on `/healthz`.

**The fence**
- **The boundary is the network.** `videorender` sits on its own network, declared
  `internal: true`, and only `api` and `videorender` join it. The api's `networks:` list and
  its comment gain it. Everything below is a second layer, because the api is on that same
  network:
  - `PRODUCER_RESTRICT_PAGE_NETWORK` (always on in the child environment) refuses loopback,
    link-local, private addresses, bare service names such as `api`, and `.internal`. Read
    in HyperFrames 0.10.44's capture proxy and tried from a page in V0.
  - The api refuses any `http:`, `https:` or `//` reference in the HTML or CSS before it
    builds a project. HyperFrames' compiler would otherwise try to download them. This is a
    lint: a URL a script assembles is caught by the two layers above, not by it.
  - *Changed in V0:* no `VIDEORENDER_TOKEN` and no `--host-resolver-rules`. The page cannot
    reach the sidecar's port (the restriction above) and nothing else shares the network, so
    a token would only guard against code already running as the sidecar's own user, which
    can read the token from the server's environment anyway. HyperFrames launches Chrome
    itself and takes no extra flags. Revisit both if Chrome's own sandbox can be turned on
    here, because that is what would make a token mean something.
- **Container hardening.** Root filesystem `read_only`, `init: true` (uvicorn reaps
  nothing), `cap_drop: ALL`, `no-new-privileges`, a non-root user, `pids_limit`,
  `shm_size: 2gb`, `logging: *logbound`, and env-overridable `${VIDEORENDER_MEM_LIMIT:-20g}`.
  The CLI runs in its own process group, and a cancel or timeout kills the whole group
  (Chrome workers and ffmpeg included). At most two lint or snapshot runs beside a render.
- **Leaving the language model room.** `nice` 10 and `VIDEORENDER_WORKERS` (8) by default; a job may ask for 1 to 12 workers
  (never more than the container's cores). No
  `cpus` cap: Docker refuses one above the host's core count. A `cpuset` away from
  llama.cpp's and Kokoro's cores is decided from V0's tokens-per-second measurement.
- **Scratch.** A named volume (`videorender_scratch`); each job's project, temp files and
  HOME are inside its own directory and wiped when the job ends, everything at boot. A
  named volume cannot be size-capped, so instead a page may declare at most 900 s
  (`VIDEORENDER_MAX_VIDEO_SECONDS`), and a render that leaves under 8 GB free
  (`VIDEORENDER_MIN_FREE_GB`) is stopped. Capture already streams to the encoder ("encode
  during capture" in the CLI's own report). The scratch is not tmpfs, because tmpfs counts
  against the memory limit, and the CLI refuses to start with under about 1 GB free in its
  temp dir.
- **It holds nothing.** No database URL, no blob volume, no secrets.

**Owner pictures and sound reach it.** This is the posture `render_html` already takes:
`agent/htmltools.py`'s `inline_image_refs` inlines chat images and attachments into
`htmlrender`. The comments in compose and `Dockerfile.htmlrender` still say htmlrender "never
receives owner images", and V0 corrects them. The network fence is why this is acceptable.

**Its API.** One job at a time:
- `POST /jobs` takes a project tarball (at most 1 GB) and options (fps, `draft` or
  `standard`, size). It answers `{job_id}`, or 409 while a job runs.
- `GET /jobs/{id}` returns state, frames done and total, and any error.
- `GET /jobs/{id}/output` and `GET /jobs/{id}/poster` return the files, and
  `GET /jobs/{id}/source` the render's own file when the delivery pass re-encoded it
  (`has_source` in the job).
- `DELETE /jobs/{id}` stops a job and wipes it.
- `POST /jobs?start_s=&end_s=` renders only that span: spliced into the earlier render the
  tarball carries at `_jb_base.mp4`, or with none as a clip of its own (§Span renders).
- `POST /lint` and `POST /snapshots` answer in one call each.

**Output encoding.** H.264 High, yuv420p, BT.709 tags, AAC 192k and `+faststart`, so iOS
plays it and can seek.

**CI and tests (rule 11).** The backend suite owns the sidecar's Python, as it does for
`htmlrender` and `pysandbox`:
- `backend/tests/unit/test_videorender_server.py` loads the server by path, with the CLI
  faked.
- A compose-topology test asserts the network is `internal: true` with members exactly
  `{api, videorender}`, no profile, and `read_only`, `cap_drop` and `pids_limit` set. It is
  modeled on `test_pysandbox_server.py`.
- `deploy/videorender/**` and the Dockerfile join the backend `changes` filter.
- A PR-gate `docker build` smoke-runs `hyperframes --version` and one two-second render.
  Otherwise the first check of a broken Dockerfile would be the owner's Ops → Update.
- Nothing typechecks `deploy/videorender/` beyond the backend's own tests unless this PR adds
  it, and this one does: it goes into the backend's pyright `include`.

The Ops screen gains `videorender` under "Assistant tools", with a `SERVICE_WHAT` line.

## 4. Audio as a source the page can read

Nothing plays during a render, so the page can't analyze sound live. Instead the api
analyzes each audio track once, beforehand, and gives the page the results. This is new
code in `jbrain/video/audio_data.py`, using numpy only.

**The analysis**
- **Decode.** To mono 44.1 kHz through ffmpeg, with the `media.INPUT_PROTOCOLS` guard.
- **Bands.** An STFT with a 4096-sample window and a 1470-sample hop (one frame at 30 fps),
  pooled into 16 log-spaced bands up to 16 kHz. Each band is normalized to its 98th
  percentile, so one transient can't flatten the whole track. `rms` and an onset envelope
  are computed per frame.
- **Beats.** Beat times come from the onset envelope: tempo from autocorrelation, folded
  into 70–180 BPM, then beat tracking. The output is beat times, not a constant BPM.
  Downbeats are chosen by testing the bar phase against `music/loop.py`'s `beat_levels` and
  are reported with a `downbeat_confidence`. When confidence is low, cuts fall back to beats
  rather than bars.
- **BPM hint.** A `generated_music` row's requested BPM seeds the search but never overrides
  it. ACE-Step treats the requested BPM as a soft condition, and 1% off is 1.8 s of drift by
  minute 3.
- **Validation.** V1 checks the analysis against several ACE-Step tracks whose BPM is
  known.

**How the page reads it**
- **The data file.** The api writes `audio/audio-data.js`, which sets `window.__audio`,
  and injects it as a synchronous script before the timeline. It is never inlined into the
  HTML (10 minutes is about 3 MB as JSON) and never shown to the model. Values are stored as
  quantized Uint8 columns (about 320 KB for 10 minutes).
- **The helper.** A vendored `jb-audio.js` rebuilds HyperFrames' own audio-reactive shape,
  `{duration, fps, totalFrames, frames[].{time, rms, bands}}`, so its examples work
  unchanged. It also adds `bandsAt(t)`, `rmsAt(t)`, `beats`, `downbeats` and
  `beatPhase(t)`.
- **The master out.** A page that plays more than the soundtrack once from 0 s (a second song,
  a repeat, narration) is read from a mix of everything it plays, made at build after the mix
  (`video/master.py`, `AUDIO_MIXING_PLAN.md` "The master out"), with each song's beats and sung
  lines laid out where it plays.

**Mixing**
- The track goes in as an `<audio>` element at `data-start="0"`.
- Narration lines go in as `<audio data-audio-group="voiceover">` elements at their cues,
  with `data-fx-carve` on the music. V0 confirms that carving works in a CLI render, not only
  in Studio.
- Since 2026-12-21 the levels are measured, not guessed: `AUDIO_MIXING_PLAN.md`'s build-time
  mix gains every file to -16 LUFS, rides the music, ducks it under each line by a computed
  depth (replacing the recipes' fixed 0.35 lane), and limits the master at -1 dBTP; the
  finished MP4's loudness is on the card and in `video_status`.

## 5. Jerv's tools

They are wired at startup when `videorender_url` is set (default
`http://videorender:8000`), as the `OPTIONAL_VIDEO_TOOLS` set in `agent/readtools.py`, and added
to jerv's list in `agent/agents.py`. Each has a `.tool` file in `agent/tools/`.

1. **`video_assets`**: gathers the material. It takes:
   - pictures: chat image ids, attachment ids, or 8-character prefixes, up to 200 (40 was
     too few for a music video, owner 2026-12-20; the sidecar's 1 GB and 2,000 files per
     project are the real ceiling)
   - video clips: attachment ids
   - audio: an attachment or a `generated_music` id
   - narration lines

   It returns a manifest of short names the page uses:
   - each picture's file name and size
   - the track's length, beat times, bar times and confidence
   - each line's spoken length and a **suggested start** (on the beat or bar nearest an even
     spread over the track, up to the recipes' 3-minute cap, or over the lines' own length
     with no track). A recipe with no `seconds` runs at least to the last line's end. A
     recipe of another length (a `seconds`, or a clip slideshow shorter than its default)
     places the lines again over its own length on the same beats and bars, and refuses only
     when the lines one after another cannot fit: a line is never dropped or trimmed.
   - at most 256 assets in all, the render's limit, checked before any speech is made

   The manifest is stored per chat (`app.video_assets`). Called with nothing, it also lists
   the chat's last three pages (`draft_id`), its last three videos
   (`video_id`, title, status, length) and each narration line's words. A plan's continuation
   turn starts from the plan alone, without the chat, so this is how it finds the page an
   earlier turn checked instead of asking the owner for the id.
2. **`make_video`**: two ways in.
   - **A recipe**, which is the common path and needs no HTML:
     `recipe="slideshow"` with `params` (the order, `transition` crossfade/cut/push,
     `cut_on` beat/bar/4 bars, motion amount or `pan` (a sideways slide with no zoom, for
     slow music), `crossfade_s` (each blend's length, 0.2-8 s), captions, narration on or
     off, `aspect`). The
     api fills the template from the manifest, so "here are four photos and this MP3" is
     one `video_assets` call and one `make_video` call. The recipes:
     - `slideshow`
     - `title_card`
     - `lyrics`: owner-supplied lyrics placed on the beats, since word timing from whisper
       is later work (§8)
     - `spectrum`: bars, a ring or a waveform, over a still or a color
     - `parallax`
     - `chart_story`
     - `puppet`: Tinker Tom or Scout speaking the narration full frame; slideshow, parallax
       and chart_story also take a `presenter` puppet in a corner (`PUPPETS_PLAN.md`); a
       hand-written draft takes one through `check_video draft_id presenter`
   - **Free-form HTML** for richer asks. It references a `draft_id` that `check_video`
     made, never the whole page again.

   It also takes `quality` and a title. Every page is built at full size (1920x1080,
   1080x1920 or 1080x1080), so the card's "Render full quality" of a draft-quality video is
   full size too. `standard` is HyperFrames' `looks` (CRF 16). `draft` (2026-12-20, for
   reviewing a 4-minute video before its full render) is the same page painted a third the
   size each way, 640x360 for 1080p, with HyperFrames' `draft` preset (x264 ultrafast, CRF
   28). The owner's bar is that the draft is one to one with the final, so the page is never
   rewritten: Chrome lays it out at full size (`vw`, `vh`, `innerWidth` and every pixel as in
   the final) and only rasterizes it at a device scale of a third. HyperFrames' resolver only
   scales up, from its `--resolution` presets, so the image patches it to read
   `JB_DRAFT_SCALE`, which the sidecar's `draft_scale` sets for a draft render alone (the
   build fails if the pinned release loses that line). A scale other than 1 takes
   HyperFrames' screenshot capture rather than BeginFrame (BeginFrame ignores the scale), so
   the saving is in raster, encode and file size, and a draft renders `--sdr` because the HDR
   compositor refuses a scale under 1 (an HDR clip is tone-mapped in the draft only): a 60 s 1080p lyrics page took 76 s at
   standard and 29 s as a draft. A first cut shrank the page instead (the root's size cut to
   a third, its children zoomed back down, 12 s for the same page) and was dropped because
   `vw`/`vh` and `innerWidth` saw the small viewport. The row keeps the page's size, so the
   card shows the draft's (`draftSide`) and the full render is full size. Jerv offers a
   draft first for a video over a minute or so. A draft page renders at the `data-width`/`data-height` its root
   declares, whatever `aspect` says. It returns as soon as the render starts, with the card, so Jerv's turn is free while it
   renders (owner, 2026-12-20: a 4-minute wait had handed over mid-render, the live view
   swapped for the plain card, and the turn ended on a promise to watch the video later).
   `video_status` says where a render stands, as text with no second card; to have the
   finished video before going on, Jerv waits with `wait` and checks again. A made video's
   answer carries its loudness and what checks that need no model found (`video/qc.py`):
   silent, off target or clipping (the mix's own `audio_check`), a rendered length off the
   page's declared one, and black for a second or more at the start or end (one ffmpeg
   `blackdetect` pass over the stream's first and last 2 s, remembered by sha). When Jerv can
   watch, it is told to watch the video at `watch_video`'s defaults and fix or flag what it
   finds before telling the owner it is done, unless the owner asked it not to wait (owner,
   2026-12-23). `stop_video`
   ends a render Jerv no longer wants (owner, 2026-12-21: Jerv rendered a stale page, saw it,
   and could only start the right one beside it): the render leaves the queue or its sidecar
   job is deleted, the row is kept as failed with "the render was stopped before it
   finished" (written only while it still reads `rendering`, so a render that finished in
   the same moment keeps its video), no one is notified, and the card shows the stop as it
   polls. A builder stops only its own; jerv stops its builders' too. The card's live
   view (`VideoRenderStatus`, drawn inside `generated_video` while it renders, fed by the
   status route and `GET /api/videos/{id}/strip`) is a one-line pill: the frame the
   render has reached, where that is in the video (`0:14 of 0:53`), a bar and a time left.
   Tapped, it opens into a monitor over a filmstrip of the whole video that fills in as the
   render passes each still. The stills are 8 sidecar snapshots of the page (384 px JPEGs)
   the api takes beside the render once it starts, since HyperFrames pipes its frames
   straight into FFmpeg and none sits on disk to show; a deterministic page's still at a time
   is the frame the render makes there. The card asks the strip route until the stills come,
   then stops. A snapshot that finds no spare check slot on the sidecar (a `check_video`
   running as the render starts) is asked again every 10 s while the render runs, and an
   unreachable sidecar or a 5xx is tried three times; a project over 512 MB (64 MB left an
   11-minute briefing bare), a timeout, a refusal, or three failures render with a plain bar,
   each logged as `video.strip_skipped`.
3. **`check_video`**: stores a free-form page as a draft and answers with its `draft_id`, the
   lint findings, and 3–8 snapshot stills at chosen times. The sidecar's `/lint` runs
   `hyperframes lint`, then `hyperframes check` (contrast and craft off, one sample) for one
   load in Chrome; a script that throws there joins the lint report as a `page_error` error.
   Only that code joins: check's other errors are its own stops (budget, media copies), not
   the page's. Static lint
   alone passed an 11-minute briefing whose script threw on its second card (`#cd12.97` is
   not a valid selector), so every fade after it never played; snapshots looked fine. The stills go to the model as
   pictures on a seeing model, or are described on a text-only one. An edit is
   `{draft_id, find, replace}` (one or more pairs), so a fix never regenerates the page.
   Recipe output can be turned into a draft too, so a recipe video can be hand-tuned.
   JBFX fell back without a word on a misspelled option (`durration`), an unknown look or
   style, a param a gl cut has no uniform for, or a color it could not read, so a video came
   out plainer than asked and nothing said why. Each helper now checks its options against
   its own keys (a table in `jb_fx.js`) and each named choice against its list, and says what
   it used instead, once, in `JBFX.issues` and as a `JBFX issue: ...` console warning.
   `hyperframes check` reports console warnings, and `lint_report` hands those back apart as
   `jbfx_issues`, which `check_video` lists under `JBFX issues` beside the lint. They never
   hold back stills or `make_video`: the page renders, with the default. The full JBFX
   catalog (every helper's options, the transitions and looks, a worked page,
   `jbrain/video/jb_fx_reference.txt`) is not in the tool text, which every turn of every
   chat carries (about 10.9 KB, now about 6.4 KB): `check_video reference=true` answers it,
   once a chat before the first page, and the tool keeps the page rules and helper names.

   A draft follows one pad file, its only copy (2026-12-23: edits changed the stored page but
   not the file, so a later `pad_edit` and `html="pad:video.html"` undid them, and
   read_video's `video-<id8>.html` beside the taught `video.html` let Jerv render an old
   page). The file is the one `html="pad:<name>"` came from (the pad wrapper tells
   check_video, `PAD_SOURCE`), the recipe's `recipe-<name>.html` or read_video's
   `video-<id8>.html`. It is kept in the draft's stored page as a comment after `</html>`,
   since `video_drafts` has no column for it and a comment there costs no migration. Edits
   start from the file as it stands and are saved to it; `draft_id` alone checks the file
   again; a revision from another file is said aloud; `make_video` refuses a draft whose file
   has changes no check has stored. `edits` stay, because recipe and read_video drafts and
   small fixes lean on them and they no longer fork the page.
4. **`read_video`**: returns a stored video's outline (scenes, times, assets) and a fresh
   `draft_id` of its page, which follows the pad file it names (`video-<id8>.html`, a file
   already there kept with its fixes). It does not return the page itself, so it doesn't pour 8k tokens
   back into context.

**The loop is Jerv's to end.** `check_video` sets no count of revisions, new drafts or
rounds of stills: every lint-clean check takes stills, so Jerv can look again after each
change. The owner dropped the earlier caps (3 revisions a draft, 6 drafts and 3 rounds of
stills a chat an hour) because they cut heavy work short and left Jerv rendering blind
(2026-12-20). When fixes stop converging, Jerv renders the draft as it is or falls back to
the nearest recipe and says so; the turn's own tool budget is the hard stop. `make_video`
renders whatever draft exists.

**Authoring rules** (tool files and `agent/prompts/jerv.prompt`, version bumped):
- the HyperFrames schema
- one paused GSAP timeline registered on `window.__timelines`, or CSS animations
- no timers, `Math.random` or network
- fonts by installed name
- assets only by manifest names

**Director defaults**, so Jerv doesn't ask back:
- the slideshow recipe for photos plus a track
- the track's length when there is one, else 60 s, never over 3 minutes unless asked
- cuts on the bar when confidence is good
- the owner's photos in the order given
- narration only for stories or when asked
- a draft first when a free-form page is new and long
- say up front when it will take more than a couple of minutes

**Watching a video** (owner, 2026-12-15: "watch the whole video, find a cut that is a little
funky and then zoom in for 3 seconds at full resolution"). `watch_video`
(`agent/videowatchtools.py`) puts a span of a render or of an attached video in Jerv's own
context as a clip, on the result's new `ToolOutput.videos` / `ToolResult.videos`, which the
adapter sends as an `input_video` part beside the tool messages, as it already does for a
tool's pictures. It is offered only on a loop whose model watches video
(`toolregistry.VIDEO_ONLY`, `LlmRouter.watches_video`): one that takes a clip, or a
picture-only one that opts in, below. The engine samples every clip at 1 fps and scales each frame
pair up to its image token floor, so neither a rate nor a smaller size can be asked of it:
ffmpeg makes both in the clip. It samples the span at 1 to 8 fps, tiles consecutive frames
into one picture (`low`, the default, puts 16 frames of 480 px in a 4x4 grid; `medium` 4 of
960 px; `full` one of up to 1920 px) and stretches each picture to one second
(`setpts=N/TB`, `-r 1`, no audio), so the engine lands on each. The charge stays
`video_tokens_charge` on the clip's own length, 4,096 per pair; a call may use 64k, a turn
two calls' worth and a chat 8 calls an hour. At 4 fps that is about 120 s at low, 30 s at
medium and 7 s at full (3.7 s at 8 fps). A span over the budget is refused with what fits,
and the result says how a frame (and a grid cell) maps back to the video's time.

**A reviewer watches too** (owner, 2026-12-29: "have a reviewer also take things like videos").
jerv hands a reviewer helper a render (`genvideo:`) or an attached video (`att:`), and the
reviewer holds `watch_video` with its own turn's and hour's budgets. It resolves only what its
crew reaches (`chat_images.crew_reach`): a handed-over id, or a video a builder of the same
crew made, never one of the owner's by a guessed id. Builders and plain helpers do not hold it.

**On Gufo** (owner, 2026-12-19: Jerv on Gufo said it could not watch its own render). Gufo
decodes no container, so our patch 0008 gives it an `input_video` part that carries the
clip's frames, and the adapter sends the clip that way (`GUFO_ENGINE_PLAN.md` §6): the same
clip, charge and budgets as above.

**On an engine that takes no clip.** A model whose catalog entry sets `watches_stills` is
offered `watch_video` while its engine takes no clip: today a Gufo image built before patch
0008, once it has refused one. The same ffmpeg chain writes its pictures as JPEG files (`media.watch_stills`) that ride the result as
`ToolOutput.images`. Nothing merges two pictures the way the engine merges a clip's frame
pairs, so each is charged as an image: the same budgets hold about half the span (about 60 s
at low, 15 s at medium, 3.7 s at full, at 4 fps). A later turn's replay shows them
again, as it does a clip (`docs/reference/PROMPT_CACHE.md`), until the chat is compacted. `analyze_video` is
hidden on such a model, as on one that takes video.

## 6. Storage, the card, and sharing

**Tables**
- **`app.generated_videos`** (owner-only RLS with an isolation test). The columns are
  `id`, `agent_session_id`, `title`, `html_sha256`, `manifest_id`, `recipe`, `blob_sha256`,
  `poster_sha256`, `source_sha256` and `source_size_bytes` (the full-quality original, when
  the stream is a re-encode), `width`, `height`, `fps`, `duration_s`, `size_bytes`, `quality`,
  `status` (`rendering`, `ready`, `failed`), `progress`, `error`, `sidecar_job_id` and
  `created_at`. A column-level UPDATE grant covers the render outcome and `title`.
- **`app.video_assets`** (manifests) and **`app.video_drafts`** (`draft_id` → page blob),
  both owner-only with RLS tests.

**Blob references.** `BLOB_REFERENCES` gains:
- `generated_videos`: `blob_sha256 OR source_sha256 OR poster_sha256 OR html_sha256`
- `video_drafts`: its page blob
- `video_assets`: a jsonpath clause over the manifest's picture, clip, track, narration and
  audio-data shas, as the frames entries do

**Render jobs** are an api background task: the CPU work is in the sidecar, and the api only
polls it. Music's jobs are forgotten on a restart; these are not, and that part is new.
- The row records the sidecar's job id.
- A boot sweep runs on the owner's RLS context. It re-attaches a `rendering` row if the
  sidecar still knows the job, and otherwise marks it `failed` with "the box restarted
  mid-render". Ops → Update recreates the sidecar too, so that case is the common one. A job
  the sidecar is busy with that no row names is deleted, so it cannot block every render;
  the same check runs when a start meets a 409 (an orphan seen twice, with no debug probe
  running, is deleted), so a job whose status and delete both went unanswered cannot block
  renders until the next restart either.
- One render runs at a time. A second ask waits while the one ahead makes progress (its
  build steps, its follow limit, its output streaming), and is refused with a reason once
  it has made none for 10 minutes; a third is refused at once (409). A stop lands between
  build steps, so a render stopped while it packs never tars or starts. A page declaring
  over 900 s, or an odd width or height (x264 needs even sides), is refused at the check
  with the number; a sidecar refusal on start (a 4xx but a 401, 403, 404 or 409) reaches the
  row in its own words. A render is followed no longer than the
  sidecar's own timeout plus a margin, and whatever stops it deletes its sidecar job.
- A row's error is one short sentence per kind of failure; the sidecar's detail is logged.
- When a render finishes, a push notification says so, through
  `jbrain.notify` (kind `video_ready`).

**Routes** (`api/videos.py`):
- `GET /api/videos/{id}` returns status.
- `/video` is served as a `FileResponse`, so Starlette answers Range requests and iOS can
  seek.
- `/download` is the same file as an attachment named from the title, or the full-quality
  original when the stream is a re-encode of it.
- `/poster`, `DELETE` (the row, its JShare link, and its stream, original and poster blobs
  unless something else holds the bytes), and `POST …/share` (a JShare video item, with
  JShare's generic advisory lock).

**Debug** (`api/debug_video.py`):
- `POST /api/debug/video/probe/start` (202 plus an id) and `GET …/probe/{id}`, since a 60 s
  render outlasts the tunnel's roughly 100 s edge. The pattern is music's `/music-probe/start`.
- `GET /api/debug/video/renders` lists recent rows with their sidecar state.

**The `generated_video` card** (`agent/views/videoCard.tsx`, `DESIGN.md` entry):
- the player with its poster, then the title, length, size and quality
- a progress bar that polls `GET /api/videos/{id}` while rendering
- **Download**, **Share**, and **Render full quality** on a draft

The frontend touchpoints are `views/registry.tsx`, the `agent/artifacts.ts` switch (so the
Artifacts panel lists videos) and `agent/shareMode.ts` (the shared-chat exclusion for
owner-only media). There is no mock gate: it is a player card in `generated_music`'s mold,
and the owner asked for no UI design work here.

## 7. Security and the non-negotiables

- **Rule 1:** no new LLM call. Jerv's turn writes any HTML, and Kokoro goes through the
  existing TTS path.
- **Rule 2:** pictures, clips, tracks, narration, pages and outputs all go through the
  BlobStore. Tarballs live only in an api temp directory and the sidecar's scratch.
- **Rule 3:** every new table is owner-only with an isolation test. Ids are resolved on the
  owner's session, and an attachment only under its own chat's read context.
- **Untrusted markup** runs only in the fenced sidecar (§3). The owner's browser receives an
  MP4, never markup.
- **Caps:**
  - 10 minutes of video, pending V0's long-page measurement
  - 1 GB per project and 2 MB of HTML
  - 40 MP per picture (the `chat_images` guard) and 100 MB per audio or video file
  - container limits and a per-frame timeout
- **Rule 8:** the image carries its own toolchain. The backend tests fake the sidecar's HTTP
  API, so `scripts/dev-setup.sh` changes only if a test needs Node.
- **Rule 10:** no host step, no `.env` edit and no model download. Failures show on the card
  and on `GET /api/debug/video/renders`.

## 8. Later, not now

- Word-timed lyrics and captions from whisper.
- Living stills from a generative model, if one gets a clip under about a minute here.
- Depth parallax layers from Depth Anything V2 for the `parallax` recipe.

## 9. Waves

| Wave | What lands | Done when |
|---|---|---|
| **V0** spike | the `videorender` image and fenced service, its job API, compose and Ops wiring, the CI build gate and topology test, the probe routes, corrected htmlrender comments. A fixture with a GSAP timeline, CSS Ken Burns, a track, a carved narration line and spectrum bars. Measured on the box: minutes per minute of 1080p30 at 4 and 8 workers, peak RSS per worker, Jerv's tokens per second during a render, lint and snapshot latency, a 10-minute page. The egress test: the page and the compiler both fail to reach `api`, the sidecar's own port, `169.254.169.254`, a public IP, Google Fonts, npm and posthog | the fixture renders on the box and plays on the owner's phone, with the numbers recorded here; or §2's fallback is chosen and recorded |
| **V1** api plumbing | `audio_data.py` with its ACE-Step validation, narration in the owner's voice, the three tables with RLS tests and blob references, project assembly with the URL refusal, the render job with boot re-attach and push on finish, routes, JShare, the card and Artifacts tile | coverage gates met; a project posted through the debug API lands as a card that seeks on iOS |
| **V2** Jerv's tools | `video_assets`, `make_video` with the six recipes, `check_video` with drafts and find/replace, `read_video`, the bounded loop, rules and defaults in the prompt, `ASSISTANT.md` and `DESIGN.md` entries | "here are four photos and this MP3, make the video" yields a video cut on the bar from two tool calls, with no question back |
| **V3** tuning | real asks through the debug console's agent turn (slideshow, narrated story, lyric video, spectrum visualizer, chart story, a free-form idea) | each recipe ask lands on its first full render, and a free-form one lands without the owner stepping in |

V1 needs V0's go. V2 needs V1. V3 needs V2.

**V0 progress (2026-12-15).** Built: `deploy/videorender/` (server, pinned `hyperframes`
lockfile, smoke page), `deploy/Dockerfile.videorender` with its own Chrome pin
(`deploy/chrome/chrome-for-testing-videorender.json`), the compose service on the `video`
network, the Ops entry, the CI build gate, `test_videorender_server.py` (job API, unpacking,
child environment, compose fence), and the probe routes in `jbrain.api.debug_video` over a
synthetic project (`jbrain.video_probe`). Found while building it:

- The CLI refuses to start with under about 1 GB free in its temp dir, so `TMPDIR` is a
  per-job directory on the scratch volume, not the `/tmp` tmpfs.
- The sidecar copies HyperFrames' own vendored GSAP into every project at
  `vendor/gsap.min.js`, so the api never ships a copy and the version moves with the CLI.
- In a container built from this Dockerfile, on an `internal: true` network with the compose
  limits, a 14 s 1080p30 probe rendered in 21 s on a 4-core cloud sandbox, and the container
  could not reach a public IP. The sidecar's port has no token, because the page cannot reach
  loopback (`PRODUCER_RESTRICT_PAGE_NETWORK`) and nothing else shares the network.

**Measured on the box (2026-12-15, 4 workers, Qwen4 resident).** 1080p30 at `looks`
quality through the probe:

| Video | Render | Speed | Free memory dip | File |
|---|---|---|---|---|
| 30 s | 13.1 s | 2.3× real time | (model warming) | 29 MB |
| 2 min | 51.6 s | 2.3× | 4.0 GB | 118 MB |
| 10 min | 196 s | 3.1× | 3.9 GB | 591 MB |

- The chat model (Qwen4 35B-A3B, 700 output tokens) took 16.2-17.1 s idle and 18.2-23.2 s
  during a render: it keeps 70-90% of its speed. No `cpuset` is needed for V1.
- The egress test from inside a page (`fetch`, both `no-cors` and CORS, and an `<img>`) to
  `api`, the sidecar's own port, `127.0.0.1`, `db`, `169.254.169.254`, a public IP, Google
  Fonts, npm and PostHog: every one failed, and neither the sidecar's nor the api's log shows
  a single request from the page (canary paths were searched for and absent).
- About 8 Mbit/s at `looks` makes a 10-minute video 591 MB, too much to send to a phone as
  is. V1 picks the delivery bitrate (a lower quality, or a CRF re-encode for long videos).

**Render speed (2026-12-23, 85 W mode, through the probe, 60 s of 1080p30).** Full renders
stopped at about 90 frames a second however many workers captured, with under half the CPU
busy:

| Workers | 4 | 8 | 12 |
|---|---|---|---|
| Full render, one encoder | 23 s | 22 s | |
| Full render, an encoder per worker | 22 s | 15 s | 13 s |
| Draft, one encoder | 25 s | 14 s | 14 s |

- The limit was the encoder's input: HyperFrames sends every worker's frames to one FFmpeg,
  which decodes the JPEGs on one thread. The image now patches HyperFrames so each worker
  encodes its own stretch of an MP4 and the parts are joined by copy, the pool it already had
  for WebM. On a 4-core sandbox the file came out the same size with SSIM 0.996 against the
  old path (two encodes of one capture differ by that much), with keyframes still placed by
  the encoder.
- On the box, 60 s of a page where every pixel changes went from 49 s (4 workers, one encoder)
  to 34 s (8 workers, one each), of which 14 s is the delivery pass. The default stays at 8:
  12 saves two more seconds and leaves less CPU for everything else.
- A render shares the CPU with speech. While 8 workers rendered, a read-aloud's sentences took
  two to three times as long to synthesize (about 2 to 6 s for 3 to 13 s of audio) and still
  kept ahead of playback; the 60 s render took 19 to 21 s instead of 15. Chat
  speed during a render was only measured at 4 workers with one encoder (above).
- Lowering the capture's JPEG quality also relieves the decoder, but the noise it adds made
  the MP4 28% (q95) and 65% (q90) larger, so captures stay at 100.
- 8 workers failed on long videos, most likely on the container's thread limit. A 10-minute probe
  fell to one worker within seconds and took 932 s; 6 workers, or 8 on 4 minutes, did not.
  Reproduced off the box at 32 reported CPUs: 8 workers peak near 980 threads while a long
  track is mixed (840 for a short one), and at the limit threads are refused and the render
  degrades or fails. The sandbox stayed just under 1024, so the box must run slightly higher for this to
  be the cause. `pids_limit` went to 2048 and memory to 20 GB, and the same 10-minute probe then
  held 8 workers and took 123 s. Both limits and the encoders changed together, so the probe
  shows the failure gone, not which change removed it.
- The memory limit went from 10 to 20 GB as headroom: 8 workers used about 5 GB on 10 minutes,
  and HyperFrames redoes a render on one worker if its Chromes pass 75% of the limit.
- With one encoder, a capture that stalls resumes from the first unwritten frame; with one per
  worker HyperFrames starts the capture over.
- The delivery pass took 14 s for 60 s of a page where every pixel changes, against 17 s of
  capture at 8 workers, so about 2 minutes for a 10-minute video (the 0.5-0.9 s a second below is a 4-core
  sandbox). 21 of the last 100 renders needed it. The chip's hardware encoder would save most
  of that, but it means giving a GPU device to the container that runs model-written pages.
- The job's `timings` and the probe's give the wall seconds of each stage.

**Finish at the encode (2026-12-23).** A look over the whole frame is declared on the root,
`data-finish='{"grade": "teal-orange", "grain": 0.3, "vignette": 0.4}'`, and never drawn in the
page. Every recipe takes the same object as its `finish` param.

- `grade` is a preset (neutral, warm, cool, teal-orange, mono, faded, punchy; JBFX's noir,
  vintage and vivid name the last three) or `{preset?, contrast, saturation, brightness,
  warmth, tint, lift, gamma, gain}`, with lift, gamma and gain also as `[r, g, b]` for split
  toning. `grain` and `vignette` run 0-1. A number out of range is clamped. An unknown key or
  preset, or a value that is not a number, is refused by check_video and make_video
  (`jbrain.video.finish`) and again by the sidecar, each with a sentence naming what it takes.
- The sidecar reads the attribute from the page text (`page_root.canonical_root` writes it
  double-quoted) and builds the filters from clamped numbers and fixed names only. The image
  patches HyperFrames so its encoders put `JB_FINISH_RGB` (the tone curve, one `lutrgb`) ahead
  of the RGB to BT.709 conversion and `JB_FINISH_YUV` after it: saturation as a chroma LUT
  (Rec. 709 luma-keeping saturation exactly), `vignette`, and `noise` on luma alone with a
  fixed seed. A finished page renders SDR, because HyperFrames' HDR path skips that conversion.
  The direct path that overlays a BT.709 clip is off while a finish is set, so a clip is graded
  too.
- That is the one encode per worker the render already has, so drafts get it too. A draft's
  grain is the full render's scaled by the draft scale: a draft pixel averages nine full ones.
  Each encoder's stretch starts the noise sequence again. That cannot be seen in moving grain,
  and two renders of one page are the same bytes (pinned by a real encode in
  `test_videorender_finish.py` and checked through the real CLI with 2 workers).
- check_video's stills and the live card's filmstrip are snapshots, which never pass through
  an encoder. The sidecar runs the same chain over each PNG with FFmpeg, so a still shows the
  look the render will have, and a still FFmpeg cannot finish is returned as taken.
- Measured on a 4-core sandbox, shared and loaded, 6 s of 1080p30 on one worker with the
  pinned headless shell, best of three runs: capture took 21.0 s for the plain page, 35.7 s
  with a teal-orange SVG grade on the root, a canvas vignette and JBFX grain, and 18.6 s with
  the same look as `data-finish`, the same as plain within the noise. Most of the in-page cost
  was the grain; the grade and vignette alone took 21.6 s. In FFmpeg on one thread at 1080p
  the tone curve costs ~6 ms a frame, the vignette ~10 and the grain ~3. Saturation as an RGB
  matrix took 10 ms and the vignette 22 ms in RGB, which is why both run in YUV.
- Grain is noise the encoder has to keep, whichever side draws it. The 6 s page came out 85 MB
  with grain against 1.6 MB without (92 MB with JBFX's in-page grain), so a grained render
  takes the delivery pass.
- `grade` also takes `strength` 0-1, which takes every param that far from neutral toward its
  value (a preset dialed down, `{"preset": "warm", "strength": 0.4}`); clamped like the rest.
- **A look on one layer** (the owner, 2026-12-23: a vignette on the background pictures only,
  or on the whole frame, each with a strength) is JBFX on that element, a selector (every
  match) or a list: `grade(el, {look, strength})` (an SVG filter), `vignette(el, {strength,
  inner, color})` and `grain(el, {strength, size, seed})`. The vignette is one
  radial-gradient div inside the element, built once and restyled only. The grain is the same
  kind of div with `mix-blend-mode: overlay` and eight seeded 128 px noise tiles made once;
  each frame shows the tile and offset hashed from its frame number, from a draw loop on
  `window.__timelines.main` (or `grain(el, tl, {...})`), so any seek order lands on the same
  grain and no frame draws a canvas. The host gets `isolation: isolate`, so the overlay's
  z-index and blend reach nothing outside it; a static host is made `relative`, or, when it has
  no height (a bare data-shots box of absolute shots), made to fill its containing block. A
  picture takes its overlay on its one-child wrapper; slides never takes an overlay for a shot.
  Strength is 0-1 (grade's 0-1.5), clamped, with a `JBFX issue` when out of range. The
  canvas-drawer forms, `grain(ctx, t, {amount})` and `vignette(ctx, {...})`, are unchanged: a
  2D context, a canvas, a drawer's host or a t picks them.
- With gl cuts: a shot's own overlay (and its grade) is inside the shot, which the cut's
  canvas covers, so it drops out while the shader draws the bare pictures, as text inside a
  shot does. An overlay on the shots' box sits after the cut's canvas at z-index 99999, so it
  stays on through the cut; the reference says to put background looks there.

**Span renders (2026-12-23).** A page's frames are a function of time, so a revision that
changed one part of a video renders that part again and splices it into the earlier render.
`make_video` takes `span=[from_s, to_s]` with a `draft_id` (and `into_video_id` to name the
earlier video); Jerv knows what it edited, so nothing is guessed from the page.

- **Which earlier video.** The chat's newest ready full-quality video of the page's size, frame
  rate and length (to half a frame), whose every asset is still the same bytes under its name
  and whose track is the same track (`render.assets_kept`; a new picture is fine). Its own file
  (`source_sha256` when the delivery pass re-encoded it, else the video) goes in the project
  tarball. It must be this page's: its stored page has the same text or is a draft of the same
  pad file (the pad mark after `</html>`), and one of another pad file is never taken; a fitting
  video whose page cannot be told apart is taken only when it is the one that fits, and two
  such need `into_video_id`. Its root must declare the same id, size, length, `data-finish` and
  `data-mix` (`render.root_misfit`), since those show outside the span. None that fits, or one
  over the 1 GB project cap with it, renders the page whole, and the tool's answer says why. The result is a new video and card, as Render full quality
  makes one; the earlier video is untouched. No migration: the span lives on the in-memory
  render, not the row.
- **The sidecar.** HyperFrames' own `--start`/`--end` render the span (they round to the nearest
  frame, and turn off the streaming encoder, so a span takes the disk route with one encoder).
  The span is widened to the base's keyframes on each side, read with ffprobe, so the base is
  cut by copy: FFmpeg's concat demuxer takes the base up to the keyframe's decoding time, the
  span, and the base from the next keyframe, each stretch stating its length so B-frames shift
  nothing. The span renders `--sdr`, and a base that is not 8-bit H.264, or not the page's size,
  rate and frame count, renders whole (`span_note`). A span encoded unlike the base (its
  avcC differs) fails the job rather than join badly, as does a joined file whose frame count
  is not the base's. The sound is cut at the same frame times and encoded once over the whole
  video (AAC 192k), a side without sound filled with silence. The delivery pass and poster run
  on the joined file as on any render.
- **Measured (4-core sandbox, a 60 s 1080p30 GSAP page with a stereo track, 4 workers).** A full
  render took 123-137 s; the span 20-30 s, widened to 15-30 s by the base's keyframes, took
  46-48 s in all (probe 3.5 s, capture and encode 36 s, splice 4.5 s). Every frame outside the
  span was bit-identical to the earlier video; against a full render of the revised page the
  whole video measured PSNR 64 dB (two encodes of one capture), and the sound differed only by
  AAC's re-encode, with nothing at the seams. As a draft, the 10 s clip took 18 s against 55 s
  for the whole page's draft.
- **Keyframes set the cost.** With 8 workers each encoding its own stretch, a 60 s video has a
  keyframe at least every 7.5 s (8.3 s, x264's default interval, within a stretch), so a span
  can grow by that much on each side. `--keyframe-interval 2` did not change the keyframes on
  the per-worker path, so renders were left as they are.
- **A draft span** (`quality="draft"`) renders the span alone as a short clip, at a third the
  size, to check one section's motion; its card is a video of that length. The card's stills
  are of the span, timed from its start; a splice's wait on the sidecar's plan, and are of the
  whole page when it renders whole. `video_status` checks a draft clip's length against its
  span while the api remembers it (in memory; a restart forgets it).
- The image's build renders one second of the smoke page with `--start 1 --end 2` and checks
  that it starts on a keyframe and is encoded as a full render is, so a CLI pin that breaks
  splicing fails the build.

V0 is done (2026-12-15): the owner gave the go and skipped the 8-workers-against-4 and
carved-narration checks; both move to V3 tuning.

**V1 landed (2026-12-15).** The asset store, the analysis, narration, the render service and
the video card. Learned building it:

- `audio/audio-data.js` is about 445 KB per 10 minutes of audio (base64 Uint8 columns).
- Audio with no pulse (silence, speech) reports `bpm` 0 with no beats or downbeats.
- Manifests are append-only: the newest row for a chat is its current manifest.
- A video's length is its frames over its fps, exactly; no ffprobe.
- The "video ready" push goes through `jbrain.notify` with kind `video_ready`.
- The render layer takes no blob sha from a caller: a page is a draft id or page text, and
  assets only a manifest id. One render waits behind the running one at most, and nothing is
  packed until it holds the renderer.

**V2 landed (2026-12-15).** Jerv's four tools (`video_assets`, `make_video` with the six
recipes, `check_video`, `read_video`), the prompt's Videos section and the tool docs. Learned
building it:

- HyperFrames' lint refuses "Noto Serif" (not installed in the image) and a `<video>` timed
  inside a timed element; the sidecar renders `--strict`, so either fails a render. Recipes use
  "DejaVu Serif" and time the clip itself.
- `draft` kept the frame size and only cheapened the encode (x264 ultrafast, CRF 28), so
  recipe pages are always built at full size and the card's full-quality render is truly 1080p.
  Since 2026-12-20 a draft is also painted at a third the scale (§V2 `make_video`).
- Narration is placed over the recipe's own length, re-spread when an asked length differs
  from what `video_assets` assumed; a line that cannot fit is refused, never trimmed.
- The check loop is bounded per chat as well as per draft: 6 new drafts and 3 stills rounds an
  hour, counting only `check_video`'s drafts (`video_drafts.origin`). (These bounds went on
  2026-12-20; see §5.)
- The delivery bitrate for long videos was not changed in V2 and moves to V3 tuning.

**V3 progress (2026-12-15).** The first real ask through the debug console's agent turn (four
photos, "compose a short upbeat synthwave track and make a video of these with it") rendered in
about two minutes end to end, from `generate_music`, `video_assets` and `make_video`. Two misses:

- The row read 40 frames and 1.3 s for a 40 s video: the CLI's last progress stage,
  `assemble`, counts seconds of audio, and the sidecar kept whatever stage spoke last. It now
  keeps the frame counts of `capture` and `encode` only.
- ACE-Step's own 122 BPM four-on-the-floor track scored downbeat confidence 0.2 (every beat is
  as loud as the next), so the slideshow cut evenly, off the beat. Recipes now cut on the bar
  grid whatever the confidence, since every bar line falls on a beat; only narration still
  waits for trusted bars.
- The delivery bitrate is now capped. HyperFrames' `looks` quality is CRF 16 with no ceiling,
  so a kaleidoscope page came out 371 MB for 48 s of 1080p (~65 Mbps) and the owner's phone
  could not stream it. After a render the sidecar probes the MP4 and, over 14 Mbps (scaled by
  pixel count from 1080p), re-encodes it in place with x264 `veryfast` at CRF 20 under a
  12 Mbps peak (`-maxrate 12M -bufsize 24M`, scaled the same way), with `+faststart` and the
  AAC sound copied. That takes 0.5-0.9 s per second of noisy 1080p30 on 4 cores. A lighter
  file whose index is at the back is only remuxed, though HyperFrames already writes
  `+faststart`. The job shows the stage `deliver` while this runs and reports the render's own
  size as `source_bytes`. A pass that fails, runs out of time or meets the disk guard keeps the
  render's own file.
- A capped video keeps its original too (the owner: "a streaming quality and a download
  quality"). The sidecar keeps the render as `source.mp4` beside the re-encoded `out.mp4`; the
  api stores both blobs, recording the original as `generated_videos.source_sha256` and
  `source_size_bytes`. The player streams the lighter file, and the card's Download fetches
  `/download`, labeled *Download original · 371 MB* when there is an original. Under the cap
  there is one file and the download is the stream. Deleting a video now unlinks its blobs
  once nothing else references them (`blob_refs`), since an original can be hundreds of MB.

**V4 helper library (2026-12-15).** Jerv was hand-writing canvas drawing, layout math and text
effects in every free-form page (one podcast intro took ~97k characters of reasoning), so every
project now ships `vendor/jb-fx.js` (`jbrain/video/jb_fx.js`, plain ES2017, `window.JBFX`) next
to the sidecar's GSAP plugins and d3. It lifts the spectrum recipe's look (stateless peak-hold
smoothing, cosine-resampled bars, ring and wave) and adds a phosphor-glow oscilloscope (wave or
lissajous, rebuilt from the 16 bands since no raw samples reach the page), a scrolling
waveform, a VU meter, film grain, scanlines, vignette, a graticule, Ken Burns, beat and bar
placement, a pulse, `fitText` and a typewriter. Every drawer is a pure function of t, since
HyperFrames seeks frames in parallel and in any order: afterglow samples the track at
t - k/fps rather than keeping state, grain is seeded per frame, and canvas work runs through
`JBFX.drawLoop`, which composes with the timeline's own `onUpdate`. Without a track the drawers
move gently from t on a 120 BPM grid. The page loads the file itself; nothing injects it.
`check_video` lists the libraries (the full reference and an example page come from
`check_video reference=true`), and Jerv's prompt says to reach
for them before hand-writing effects. The prompt also has Jerv paint a video's set of pictures
from its first one (`edit_image` with the first as source, keeping characters and style), the
way RPG scenes keep their faces, since separate `generate_image` calls drew different girls. A hand-written song page that left out its `<audio>` rendered mute, so `build_project` now adds
the chat's track from 0 s (`recipes.with_track`) to any page that plays no audio of its own,
and `check_video` says so. The owner's first JBFX video showed spectrum bands at zero most of the time: the track's bands
are linear amplitudes and were squared, so a -20 dB band drew at 4%. JBFX and the spectrum
recipe now read them in decibels over 36 dB, and `JBFX.spectrum` takes a documented `gain` and
`floor` (Jerv had guessed both before they existed, then hand-rolled a drawer).
Jerv's next pages still re-derived Ken Burns per shot, caption fades, title cards, scene cut
times, lerp/ease/fbm and its own scope and beat pulse, so JBFX v2 adds scenes (`cutTimes` on
the bar grid, `slides` with drift and crossfade, push, wipe, zoom or flash cuts, `fadeOut`),
text (`captions`, `titleCard`, `lowerThird`, `countUp`, `scramble`), looks (`particles`,
`synthGrid`, `beams`, `noiseWash`, `hueCycle`, and `spin` scaled by `coverScale` so a turned
layer never shows its edges) and the maths (`lerp`, `ease`, `mix`, `fbm`, `clamp`), and
`check_video` adds a hint, never an error, when a page redefines one of them. `fadeOut` fades
the picture only: the renderer reads `<audio>` fades from the page's HTML before scripts run. JBFX v3 aims at production finish: SVG-filter grades (`grade` looks), `bloom`, `filmLook`,
`lightLeak`, `beatFlash`, `chromatic` and `letterbox`; camera `shake`, `parallax` and `focusPull`;
whip, glitch, dissolve and iris cuts in `slides` (or a list taking turns); `react` binding a
property to a band of the track; and `kinetic` and `karaoke` text, where per-frame filters and
moves on one element compose instead of overwriting each other.

**V3 progress (2026-12-17).** The owner's 140 s, 25-shot music video, built free-form by hand,
showed four ways a page's own use of `jb-fx.js` went wrong without any error:

- `slides` turned shots 2-25 on at their cuts but never the first, and the page hid every shot
  in CSS (`.clip{opacity:0}`), so it opened on 7.5 s of black. `slides` now shows the first
  shot too, from frame 0 or from its start.
- Half the helpers read `dur` and half `duration`, so a `kenBurns({start, dur: 7.5})` ran for
  the whole video. A helper that reads `duration` now takes `dur` too (not the reverse, since
  a `dur` elsewhere can mean time on screen), and `kenBurns` takes `zoom` as shorthand for
  its end scale.
- `parallax({zoom: 1.05})` doubled the layers' scale: zoom is how much they grow (0.04). A
  zoom of 1 or more is now read as a scale.
- `captions` sat at 8% up, under a 2.39:1 `letterbox`'s bottom bar. They now sit above the bar,
  whichever is placed first.

`check_video` spells out those options. (A draft's "last revision" went with the caps on
2026-12-20, so a page with lint errors is now always told to fix them.)

**FX library from real use (2026-12-17).** Eighteen pages across the owner's video chats made
about 280 raw GSAP calls for every 70 into `JBFX`, mostly rebuilding what the library almost
did. Six changes followed:

- `check_video` counts the HyperFrames warnings about its Studio editor (nested shots, dense
  tracks, duplicate media, missing editable ids, file size) in one line instead of listing
  them; they were 270 of the lines read back on revisions.
- A `slides` shot may name its own `transition` (or `cuts[i].transition`), so "hard cut on a
  section, flash on the chorus" no longer needs a rotating list.
- A `data-shots="p1.png p2.png"` element is filled at build time (`render.expand_shots`) with
  one full-frame shot per picture, every name checked against the manifest's pictures, and
  `slides` takes that container with `cuts` timing its children by index.
- `fadeIn`, an `endCard`, and a `dip` transition through black (or `dipColor`).
- A `morph` transition: both shots warped by an SVG displacement map, strongest mid-cut, as
  they crossfade.
- `kenBurns` with no duration lasts the timed element it sits in. A generated track's lyric
  check rides in `audio-data.js` as `lyrics` (sung lines in seconds, unheard lines left out)
  and `JBFX.lyrics` captions them, so lyric times are never typed in.

**Shader cuts (2026-12-17).** HyperFrames already runs its Chrome with SwiftShader WebGL, so a
cut can be a real fragment shader. `jbrain/video/jb_gl.js` is appended to `vendor/jb-fx.js`
(one tag still loads everything) and carries 27 transitions from gl-transitions 3.7.0 (MIT,
the notice kept in the file): liquid and melt, burn and dissolve, glitch and tape, and hits
for a drop. A `slides` shot whose `transition` is `"gl:<Name>"` (with optional `params`) is
drawn on one WebGL canvas above the shots for the length of the cut, straight from the two
shots' pictures as textures, each placed where layout has it that frame, so Ken Burns and
`object-fit` carry through and text above the shots stays above the cut. Nothing captures the
DOM and nothing is kept between frames, so it stays a pure function of t; without WebGL, or
for a name not listed, the cut is a crossfade, and `check_video` hints at the unknown name.
`JBFX.glCut` does the same between any two elements. Measured at 1080p on 4 cores: 31 to
612 ms a frame, so a 0.8 s cut adds 1 to 15 s of render; `check_video` lists each one's
cost. Effects that keep state between frames (Milkdrop/Butterchurn feedback, particle sims)
stay out, since frames render in parallel and in any order.
A crossfade fades the shot on top in while the one under it stays opaque until the last 30%
of the blend: fading both from the start let the backdrop through mid-cut, a dip toward black
(2026-12-19). For the same reason `check_video` hints when a hand-timed page's picture clips
meet end to end, since a clip vanishes at the end of its window and a fade-in there starts
from the backdrop.

**Shader looks (2026-12-17).** `JBFX.shaderLook(shots, tl, {look, on, at, band, amount})`
redraws each shot's picture through one of our own fragment shaders on a WebGL canvas inside
the shot, using the same picture placement as the shader cuts. The hit looks (shockwave,
zoomBlur, rgbSplit, glitch, twist, bulge, pixelate) ride the beat grid, `at` times or a band
of the track and hide the canvas between hits, so the plain picture shows. The style looks
(halftone, crt, kaleido) hold at `amount`. Each costs 20 to 50 ms a 1080p frame (zoomBlur
about 225), only while it draws.

**Lyric presets (2026-12-17).** `kinetic` gains five lyric-video styles: stomp (words slammed
down), slot (letters rolled in on a drum), drop (letters bounced in), flip (words turned like
cards) and stretch (letters snapped back from a stretch). `on: "beat"` lands one word or letter
per beat instead of a fixed stagger. `karaoke` gains `style: "sweep"`, each word's color
wiping across while it is sung, set from t. `captions` and `lyrics` take `kinetic` (and `on`),
so the song's sung lines come in with a style. `jb_fx.js`'s size cap rose to 100 KB for these.

**Beat-cut tricks (2026-12-17).** `zoomPunch` (a scale punch with a flash on each kick) and
`stutter` (an element jumping between three seeded positions in whole steps for a moment, like
frames caught repeating) go through `nudge` and `filt`, so they add to a shake, a grade or a
react. `montage` lays copies of several pictures in a split, 3-column, 2x2 or 3x3 grid over the
frame for a stretch such as a chorus, a cell popping in on each beat, while the shots underneath
keep their own moves. Mirror, vertical mirror and quad join `shaderLook`'s style looks.

**Depth parallax (2026-12-17).** A picture marked `data-depth` (or a `data-shots` element so
marked, for all its shots) gets a depth map at build time: `build_project` sends it to the
OCR sidecar's `/depth` route, which runs Depth Anything V2 Small (Apache-2.0, ~99 MB ONNX
pinned by checksum in `Dockerfile.rapidocr`, lazy-loaded and idle-unloaded like the OCR and
face nets, ~0.3-1 s a picture on CPU). The map lands at `assets/_depth/<name>.png`, a folder
no manifest name can reach, with a hidden `<img>` at the end of the body so the renderer waits
for it; the api caches maps by content so a check, a render and a full-quality re-render make
each one once. At most 12 a page. `JBFX.depthParallax(shots, tl, {move, amount, focus})` then
marches the depth map per pixel (parallax occlusion, 32 layers) so near things slide over far
ones as a dolly, pan, rise or orbit moves the camera, overscaled by the path's largest shift so
no edge shows. The sidecar grows the near side of each edge a few pixels and softens it, so
the stretch lands on the background rather than tearing a figure's outline. Any failure on
the way (no sidecar, no model, a non-image) leaves the picture flat rather than failing the
render; the first failure stops the rest, and the whole step has a 90 s deadline, because the
render holds the renderer while it waits. Only manifest pictures of at most 25 MB are sent, and
the sidecar caps a decode at 50 MP.
