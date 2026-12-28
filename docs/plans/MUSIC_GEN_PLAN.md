# Music generation: one-off tracks and looping RPG soundtracks, on the box

> **Status:** In progress · **Last verified:** 2026-12-28 (long tracks' memory allowance cut to 0.1 GB a minute from on-box 8 min probes; earlier: a chat track's card names its stage: the load, ACE-Step's planner with its token count, YuE2's phases, the decode; earlier: jerv's tracks render beside the turn, followed by `music_status`, stopped by `stop_music` or the card's Stop; jerv's renders checked for silence, `track_levels`, and tracks analyzed in `run_python`; a render short of room frees what ComfyUI and YuE2 hold before refusing; YuE2 points to its own plan; generate_music waits for its lyric check and tells jerv which lines were skipped; the lyric check's chip and timed lyric sheet on the card and the launcher; a sung track's lyric check: whisper's timed words lined up against the lyrics, the language model settling the doubtful lines, stored on the track and read by jerv's track_lyrics; jerv's songs sized to their lyrics, and a length too short for them refused; a live compose tracker in chat while generate_music or make_loop runs; cover art with no lettering, opened large to Repaint, Edit or Choose like an RPG portrait; song titles from the language model, and jerv names its own; loops cut from a track's body, clear of its intro and ending, and make_loop takes seconds; on-demand cover art; a too-big track may borrow the language model's memory with the owner's OK; the music memory estimate measured on the box; the library: search, tag filters, sort, tags, star, swipe rail, JShare links, and jerv's tracks kept out until the card adds them; tracks to 8 min with a custom length; the launcher's writing help and its ACE-Step prompting rules; long loops and the Music screen's Loop action; a sung track's caption and lyrics completed for the encoder) · **Waves:** M0🟡 M1🟡 M2✅ M3◻️ M4◻️ M5🟡 M6◻️ M7◻️

The owner wants music made on the box (2026-12-13): instrumental, ambient, video-game style
background music for the Traveller and sci-fi RPG tables. It should loop and change with the
scene's intensity (calm, tension, combat). The music is pre-generated, not made live at the
table. Jerv also gets tools to make one-off tracks from chat, as well as the loops. The RPG
loops stay instrumental; the launcher can also sing the owner's own lyrics (2026-12-13). This plan runs it the same way pictures run: ComfyUI on the box, the shared render
core's memory rules, the BlobStore, and a background task that marks each piece ready or
failed.

## Status (2026-12-14)

YuE2 on Gufo is a third, switchable music model beside both ACE-Step entries: its own plan is
`YUE2_MUSIC_PLAN.md` (Y0 built: it renders through the debug probe only).

The owner asked for a Music launcher first, the sibling of the Images launcher, to test the
model on the box before any jerv or RPG tools (2026-12-13). Built, M0 and M1 in part:

- ACE-Step 1.5 turbo is a **recommended** catalog entry (`image_gen/catalog.py`), so Ops →
  Update or Settings' Download image model syncs its ~9.3 GB with no terminal step.
- `workflows/ace_step_1_5_turbo.json` is Comfy-Org's text-to-music template in API form; the
  driver fills tags, `[Instrumental]`, BPM, key, metre, length and seed, and reads the save
  node's `audio` output.
- `ImageRenderService.render_music` / `music` run under the same lock, co-load budget, watchdog
  and keep-warm as pictures. When the warm model is a different one (klein before a track, or
  a track before a picture), it is freed before admission: the render needs none of its
  weights, so the only cost is a reload later. The language model is never touched. This
  settles §7's "memory beside klein" question. `generated_music` (migration 0301, owner-only, immutable) stores
  each track; `api/music_render.py` serves generate, the library, the audio and delete.
- `POST /api/debug/image/music-probe` renders a track unstored and reports its cost and its
  real-time factor, which is how `coload_gb` and speed get measured.
  `POST .../music-probe/start` runs it in the background and `GET .../music-probe/{id}` reads
  it, for 5 and 8 min tracks that outlast the tunnel's edge.
- The Music launcher (`screens/MusicScreen.tsx`): mock A plus mock C's mood presets, owner's
  pick (`../mocks/music-launcher/`).

Measured on the box 2026-12-13 (the owner's launcher renders, standard model, beside Qwen4):
a cold 30 s track in 29 s (the first load included), a warm 30 s in 17 s and a 2 min in 59 s,
so about **2× faster than real time**, scaling a little better than linearly.

**A 3 min track with lyrics hung the box (2026-12-14).** ComfyUI's log shows the planner and
all 8 steps finished; it died in `VAEDecodeAudio`, which decoded the whole track in one pass.
Free memory fell through the floor inside that one node, the watchdog's interrupt could not stop
it (ComfyUI checks between nodes), and the kernel's GPU workers stalled until a power cycle.
Admission had sized the render by `coload_gb` alone, the same for 10 s as for 4 min. The fix:

- The driver decodes with `VAEDecodeAudioTiled` (about 20 s of audio a tile) wherever ComfyUI
  has it, asked once from `/object_info`; without it, tracks over 60 s are refused.
- Admission adds a per-minute cost (`coload_gb_per_min`, measured below), so a long track
  that won't fit is refused with the numbers (rounded up) and a hint that a shorter one needs
  less. The music probe reports `need_gb` at its length beside `peak_gb`.
- Tracks go to 8 min (`MUSIC_MAX_S` 480; ACE-Step itself goes to 10), for the owner's 5 to 8
  minute game pieces (2026-12-14). The per-minute cost decides whether one fits beside the
  LLM: an 8 min track asks for 8 GB more than its base, and the render's floor watch backs
  that until the background probe measures 5 and 8 min on the box. The ComfyUI wait grows
  with the length (`music_timeout`: 3 s per second of audio plus 4 min, never under the box's
  configured ComfyUI wait). ACE-Step's guide warns long tracks can repeat or wander; the
  screen's custom length says so.
- The Music screen renders through `POST /api/music/jobs` and polls `GET /api/music/jobs/{id}`
  every 2 s (the step shows on the render card), so a long track never holds a request past
  the tunnel's ~100 s edge timeout. Jobs live in the API process; a restart loses only a render
  that was in flight. `POST /api/music/generate` stays as the one-request form.

Then, on the owner's word the same evening:

- **Lyrics**: an Instrumental | Lyrics switch, a lyrics box and a *sung in* language picker.
  Blank lyrics still send `[Instrumental]`; `generated_music` gains `lyrics` and `language`
  (migration 0304), so Reuse and New seed sing the same song.
- **XL as a switch, not a replacement** (owner: "keep it as an option so I can switch"):
  `ace-step-1.5-xl-turbo` is a second recommended music entry (the 4B DiT with the 4B planner,
  ~18.5 GB, `coload_gb` 28, measured below), picked per render by a Standard | XL row; the request's
  `model` names it. It fits beside Qwen4 alone; a warm klein is freed first, as for any switch.
- **Presets rewritten from ACE-Step's own prompting guide** (below).
- **No swipe-down close** on the Music screen (its scrubber drags).
- jerv's `generate_music` (M5, the first tool, `agent/musicmaketools.py`): a one-off track
  from a prompt with optional lyrics, language, model (standard or XL), length, BPM, key,
  metre and seed, through the same `ImageRenderService.music` path and the same
  refusal-not-eviction rule, shown as the `generated_music` chat card. The card is mock A of `../mocks/music-chat-card/` (owner's
  pick, 2026-12-14): the launcher's player, the musical frame, Loop and Download, details
  behind a toggle. While the tool runs, the chat shows a live tracker in the card's place
  (`agent/MusicComposeStatus.tsx`, owner 2026-12-15, the video render's pattern): the title,
  a bar that sweeps while the model loads and plans, fills with the sampler's steps, and
  creeps on while the audio decodes, an elapsed clock, and Stop. Since 2026-12-21 (owner: renders should be
  "non-blocking and cancelable") a chat's `generate_music`, and a YuE2 score edit, return as
  the render starts (`agent/musicrenders.py`): the card names the row id the track will be
  stored under, polls `GET /api/music/renders/{id}` in that tracker's look, and becomes the
  player; its Stop (`POST /api/music/renders/{id}/stop`) and jerv's `stop_music` cancel the
  render, which interrupts the model, and `music_status` reports it. A turn with no chat still
  waits inside the call, and a stems remix and `make_loop` still finish within theirs.
  Since 2026-12-22 (owner: "we're in the dark a little bit too much" while the card sat on
  "Waiting for the music model" for five minutes) the card and `music_status` say what the
  render does before and after its steps: the layers below report to `image_gen/stage.py`,
  a context sink the chat render sets. ComfyUI's socket names the node running (loading,
  reading the prompt, ACE-Step's planner with its own token count, decoding with its tiles,
  saving), YuE2 its cold start and each phase, and a stage with no count shows how long it has
  run. The render core's lock reports nothing there yet; its queue wait belongs there.
- **The loop toolkit (M2, done)** and jerv's `make_loop` (M5, the second tool):
  `music/loop.py` cuts the best-seamed whole-bar loop from a track (bar-aligned starts past
  the intro, a one-beat crossfade, gains set by how alike the two sides are so the level holds, into what followed the loop's last bar, a
  seam score of level step, spectral jump and wrap click) and writes it as FLAC, since MP3's
  encoder delay is a gap at every repeat. `make_loop` loops a track from the chat, or renders
  one sized for the loop from a prompt, and stores the loop as its own `generated_music` row
  (`loop_bars`, `source_id`, migration 0305; the audio route now serves each row's stored
  type). A loop defaults to 32 bars and may run to 256, and with no bar count the cut takes the
  longest whole 4-bar phrase run that fits, since game music wants minutes-long loops (owner,
  2026-12-14); short cells stay for chord beds. The Music screen's **Loop** action makes the
  same cut through `POST /api/music/generated/{id}/loop` (`music/loop_store.py` is the shared
  cut-and-store). The card opens a loop with Loop on. A seam the scorer flags is reported, not fixed:
  repainting it is M3. `add_music_layer` and `build_music_set` wait on M3 and M4.
- **The library** (owner, 2026-12-14): the Library tab searches name, style, tags and lyrics,
  filters by tag, sorts by date (default), name, tag or star, and every row is a swipe rail (Star, Name & tags, Share, Delete). The name, star, tags
  and an `in_library` flag are `generated_music` columns (migration 0306) behind a
  column-level UPDATE grant, so the render record itself stays immutable; `PATCH
  /api/music/generated/{id}` files a track. **jerv's tracks no longer land in the library by
  themselves**: `generate_music` and `make_loop` store theirs with `in_library` false, and the
  chat card's **Add to library** sets it (Download was already there). **Share** publishes a
  track at its own JShare link (`POST /api/music/generated/{id}/share`): the track's own blob
  becomes a JShare `audio` item, so no copy is stored, sharing again hands back the same link
  (an advisory lock makes two shares at once one), deleting the track unpublishes it, and JShare is where it is renamed or unpublished. This is the Music screen's library, not
  M6's per-game set library, which still waits on M4.
- **Covers** (owner, 2026-12-14: "only on demand", and no memory trouble): a cover is drawn
  with klein at the core's *small* size (768 px), square, from a prompt built in
  `music/cover.py` out of the track's style and its title's and first four sung lines' content
  words (no model call). klein has no negative prompt and paints any sentence it is shown as
  lettering: the first covers quoted lyric lines and came back with them scrawled across the
  sky (owner: "cover art needs to say no text"), so no line is ever quoted, the frame is "a
  painted illustration", not an "album cover" (which the model knows with a title on it), and
  the prompt ends by saying every surface is unmarked. Every render path goes through
  `ImageRenderService`, so it takes the same lock as every track and picture and is admitted
  only if it fits beside the language model; while anything else holds the lock it is refused
  at once (409, `busy()`), never queued behind a minutes-long track. The PNG is
  `generated_music.cover_sha256` (migration 0307, in the column-level UPDATE grant and in
  `blob_refs`), served at `GET …/{id}/cover`; it is not a `generated_images` row, so covers
  stay out of the Images gallery.
  - **The cover sheet** (owner, 2026-12-14: like "the profile pictures and RPG"): Playback's
    Cover action, or a tap on the cover, opens the shared picture sheet
    (`components/PictureEditor.tsx`, the same one the Traveller's portrait uses). **Repaint**
    (`POST …/{id}/cover/paint`) and **Edit the picture** by typed words (`POST …/{id}/cover/edit`,
    klein's edit model on an unkept preview or the kept cover, the no-lettering rule appended)
    return a PNG preview stored nowhere; **Choose a picture** previews a file. Only **Keep**
    (`PUT …/{id}/cover`) stores one, re-encoded to a PNG of at most 1024 px a side, so backing
    out never loses the old cover. Keep is on the always-on router: choosing a picture needs no
    image model. jerv's chat card keeps its one-tap **Make cover** chip on
    `POST …/{id}/cover`, which draws and keeps in one step. A replaced cover's PNG stays in the
    blob store, keep-all like the audio.
- **Titles** (owner, 2026-12-14: "our auto-generated titles need to be better"): a track with
  no name showed the first two clauses of its style ("Cheerful kids song · playful and
  quirky"). jerv now names its own tracks: `generate_music` takes a `title` (from the hook or
  chorus, or an evocative name for an instrumental), so a chat track costs no second call. A
  launcher render asks once it lands, in a request of its own (`POST …/{id}/title` with
  `onlyIfUnnamed`, so a name the owner typed meanwhile stands): `music/title.py` makes one
  low-tier one-shot on the `music.title` router task, which follows `agent.turn` in the small
  slot (never the chat's primed prefix) and is hidden from the per-task picker like the report
  title. A failure files nothing and the style-derived name stays. Playback's title renames in
  place on a tap, with **Suggest a name** on the same route; a loop carries its source's name.

**The memory estimate, measured (2026-12-14).** The first guesses (14 GB + 2 GB a minute
standard, 24 GB + 3 GB a minute XL) refused the owner's 3 min XL track with 26.1 GB free
above the floor (33 GB asked), while the box had rendered that track leaving 17+ GB free. The
debug probe beside the LLM, tiled decode: standard peaked at 12.5 GB cold for 30 s and added
4.3 GB warm for 60 s sung; XL peaked at 15.8 GB cold for 30 s and added 5.9 and 3.8 GB warm
for 60 and 90 s sung, so length costs little once the decode is tiled. Now standard is 14 GB
+ 1 GB a minute and XL 20 GB + 1 GB a minute (3 min XL asks 23 GB, 8 min 28 GB). A warm
model is never admitted on less than 6 GB (`_WARM_MIN_GB`), since XL's coload sits barely
over its weights while a warm render still measured 5.9 GB. (Raised on 2026-12-23: with
ComfyUI's `--gpu-only`, cold 30 s tracks peaked at 17.2 and 26.9 GB, so standard is 18.5 GB and XL
28 GB, plus the same 1 GB a minute. The warm minimum is now 7 GB, for klein 4B.) That 1 GB a
minute was never measured, and on 2026-12-28 it refused an 8 min XL track (36 GB asked) with
29.9 GB free above the floor beside Gufo. Probes the same night found length nearly free: a
cold 8 min standard track peaked at 17.7 GB (half a GB over 30 s), and XL at 23.5 GB for 90 s
and 21.2 GB for 8 min, both under its 30 s peak. Both models now add 0.1 GB a minute, so 8 min
asks 19.3 GB on standard and 28.8 GB on XL.

**Borrowing the language model's memory (owner, 2026-12-14).** Full quality, not fp8: when a
track won't fit, the launcher offers to unload the language model for that one render, with a
confirm saying what stops, and reloads it afterwards. `image_gen/llm_lend.py`'s `LlmLender` (one
per API process) holds the box first (`settings_store.RENDER_HOLD_KEY`, a time five minutes out
that a heartbeat pushes on each minute while a lent render runs, so a render queued behind
another never outlives it), so the warm keeper, residency and the worker load nothing, code
mode's reserved models included, and refuse in words that name the render. Then it unloads
every resident model, counting as given up whatever the census after shows gone (a timed-out
unload can still succeed). Lends are counted: when the last lent render ends, however it ended
(done, failed, cancelled; the give-back is shielded), it frees ComfyUI's model at once and
waits for the memory to show (`ImageRenderService.free_now`), releases the hold, and hands the
models to `residency.give_back`, which restores them even with the auto-restore switch off and
retries a few times if they don't fit yet. A crash leaves at most five minutes of hold, and boot
clears it. The yes covers one render; jerv's tool never unloads. A deliberate load from Settings
or the debug API is the owner's override and does not check the hold.

**Loops that fade out and in (owner, 2026-12-14).** A 30 s loop jerv made dipped to silence and
came back at every repeat. Re-rendering its track on the box showed why: the 40 s track it was
cut from held music for only ~20 s, then silence, and the cut took in both. ACE-Step writes a
song, with an intro and an ending, and a 60 s render wound down from ~33 s and fell silent
near 50 s. Now `music/loop.py` cuts from the track's body (its first to last bar within 3 dB of
its sustained level, bar-smoothed, with silent bars left out of that level so a track that ended
early does not call its silence the body), tries every bar line in it, and scores a loop whose
first or last two beats sit 3.5 dB or more under its middle as a fade. Its spectral part is the jump past the
music's own quarter-second motion either side of the join, since real music never scores 0
there. A track rendered for a loop is sized so the loop is at most 60% of it (45 s at least,
`render_seconds`). jerv's `make_loop` takes `seconds` and turns it into whole 4-bar phrases
(30 s at 72 BPM is 8 bars), after jerv spent a minute and a half on that arithmetic and
landed on 9, and a rough join comes back in words (fades, level step, change of sound, click).

Left in M0: the background probe at 5 and 8 min for both sizes, to confirm the per-minute
cost, and the editing route for repaint and lego. Left in M1: the editing route itself.

### Prompting ACE-Step

From ACE-Step 1.5's tutorial (`docs/en/Tutorial.md` in its repo), which jerv's music tools reuse:

- The caption is comma-separated tags or prose; both work. Cover several dimensions at once,
  since one dimension leaves the model guessing: genre, mood, instruments, timbre, era or
  reference, production, rhythm, and for a sung track the voice ("female breathy vocal").
- Never put BPM, key or time signature in the caption: the encoder takes them as their own
  inputs, and a clash between the two confuses it.
- Lyrics are tagged by section: `[Intro]`, `[Verse]`, `[Pre-Chorus]`, `[Chorus]`, `[Bridge]`,
  `[Outro]`, plus `[Build]`, `[Drop]`, `[Breakdown]`; a hyphen adds a cue (`[Chorus - anthemic]`).
  Keep tags short or they get sung. Caption and lyrics should agree on instruments and mood.
- A sung track needs both halves, so the driver supplies a missing one in what the encoder
  reads (`comfyui.sung_caption` / `sung_lyrics`), never in the stored row: a caption naming no
  voice gains "vocals", and lyrics with no section tag are sung as one `[Verse]`. Plain lines
  under a bare "Children's" caption came back instrumental (owner, 2026-12-14).
- An instrumental sends `[Instrumental]` as its lyrics; a structured one can send section tags
  alone (`[Intro - ambient]`, `[Main Theme - piano]`, `[Outro - fade out]`), a lever for loops.
- Lyric lines of 6 to 10 syllables, lines in the same place in each verse within a syllable
  or two (the model sets syllables to beats); UPPERCASE for a shouted line, `(parentheses)`
  for a backing vocal; one core image a song, no filler imagery; a blank line between
  sections. A bare `[Intro]` can run long before the first word (owner, 2026-12-14), so the
  drafts keep it short or start on `[Verse 1]`. Sources: the repo's `Tutorial.md`, its
  musician's guide, its `acestep-songwriting` skill, and its 200 `examples/text2music` cases
  (a prose caption of genre, instruments, voice and production, lyrics tagged by section).

**Writing help (built).** Under the launcher's style and lyrics, Random, Expand and Change
draft the field with the agent's own model (`agent.turn`, thinking off, the workshop slot):
`POST /api/music/assist` and `music/assist.py`, whose `style.prompt` and `lyrics.prompt`
carry the rules above. Random draws starting points (genre, mood, instruments, texture; a
theme for lyrics) so drafts differ; Expand rewrites the owner's words in full; Change revises
them by the owner's own direction, as the RPG portrait's Change something. Lyrics are sized to
the form's length and tempo, at the launcher's two bars a sung line. A draft is never stored:
it lands in the field, and Undo puts back what was there.
**Suggest tempo & key** (`POST /api/music/assist/frame`, `frame.prompt`) reads the style and
lyrics and answers a BPM and key in the launcher's ranges (40 to 200, the 34 spellings),
leaning to the common keys the model holds best.

### Lyric check (owner, 2026-12-15)

The owner noticed a sung track does not always sing all its lyrics. ACE-Step sings what fits in
the length it is given and drops the rest without a word. Two halves:

- **Before rendering (built).** `music/lyric_fit.py` reckons the length lyrics need in the
  launcher's own terms (`lyricsLengthS`: two bars a sung line, one a tag, four spare). jerv's
  `generate_music` sizes a song with no `seconds` to its words (30 s at least), and refuses a
  length when the lyrics need more than 1.2 times it (or more than the longest track holds),
  with the shortest length that fits and how many lines the asked length holds. 6/8 counts
  three quarter beats a bar, as the launcher does.
- **After rendering (built).** Once a sung track is stored (the launcher's job, or jerv's
  `generate_music`), `music/lyric_checker.py` checks it in the background: the on-box whisper
  transcribes it with word times and confidence, and `music/lyric_check.py` lines the heard
  words up against the lyrics (a global alignment with a fuzzy word match, so a repeated chorus
  pairs with its own pass). A line most of whose words were heard is sung, one with none is
  skipped, the rest changed. The doubtful lines (and sung ones heard unsurely) go to the
  `music.lyrics` one-shot, which follows `agent.turn` in the small slot, with the numbered heard
  words around each; it settles each as sung, changed or skipped and names the heard words
  that are the line. Its answer is kept only inside the window of words each line was shown,
  in order, with no two lines sharing a word, and a failure keeps the alignment's verdicts. One
  check runs at a time (they share the one whisper), and the alignment is banded, so 4000
  characters of Japanese aligned character by character take about a second. The result (each line's status, times, confidence and heard words,
  the heard words themselves, and the share of lines sung) is stored in
  `generated_music.lyric_check` (migration 0313, in the column-level UPDATE grant). The library
  carries a summary without the heard words; `GET /api/music/generated/{id}/lyrics` has it all,
  and `POST` there checks again. jerv's `track_lyrics` reads it (waiting up to 90 s for a check
  still running). `generate_music` itself waits for its track's check (the same 90 s), so its
  result already says what share of the lines were sung and names any skipped, and jerv offers
  another take before calling the song done (the owner, 2026-12-16: "the lyric check should be
  finalized before the tool calls it done"); a check that outlasts the wait is handed to
  `track_lyrics`. A loop gets no check of its own. Whisper is left loaded afterwards (its gateway
  frees it on its idle timer, and the room's voice turns share it).
- **Silence check (built, owner 2026-12-20).** ACE-Step asked for more time than its song takes
  ends the music early and leaves the rest near-silent, while the file still reads as the full
  length (a 90 s video bed that went quiet). `music/levels.py` measures a track's RMS over
  100 ms windows against its body (90th percentile); `generate_music`, `edit_music` and a stems
  mix report a silent tail of 3 s or more, a silent start of 2 s or more and a hole of 3 s or
  more, `video_assets` names a bed's silences in every summary, jerv's `track_levels` gives the
  loudness timeline, and `run_python`'s `audio` hands tracks to the sandbox as WAVs.
- **On the card and the launcher (built).** The owner picked mock A of
  `../mocks/lyric-check/` (2026-12-15): a *Lyrics 82% · 2 skipped* chip under a sung track's
  player opens a timed lyric sheet that follows the playhead, on jerv's card and on the Music
  screen's result and Playback (`screens/LyricSheet.tsx`, DESIGN.md "`generated_music`
  tool-view"). Vocal separation before whisper is measured on the box first and added only
  if whisper on the full mix is not good enough.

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

- **A render never evicts the LLM on its own** (`image_gen/render.py`); only the owner's yes
  for one render does (`llm_lend.py`, above). Music uses the same co-load budget,
  floor watchdog and keep-warm timer. `_admit` also never unloads a warm ComfyUI model to make
  room for the SAME model. A different warm ComfyUI model (klein before a track) is freed
  first, since the render needs none of its weights; see §7. Short of room with no warm model of
  its own, it frees whatever ComfyUI and YuE2 hold and reads again before refusing. XL's budget is 28 GB plus 1 GB a
  minute, measured with the debug probe's `model` on the box (above).
- **No terminal** (CLAUDE.md #10). Install, update and uninstall go through the PWA, the same way
  as "Download image model": a catalog entry, `scripts/comfyui-setup.sh` and
  `deploy/image-models-sync.sh` reading it, the supervisor's provision one-shot, On-box models.
  Anything the `comfyui` image needs that it lacks (a custom node pack) means building our own
  layer over the third-party image, shipped through Ops → Update, never a manual step on the box.
- **Rules 1 to 3.** No LLM call in the render path. Bytes go through the BlobStore. Every new table
  is owner-only under RLS, with its isolation test.
- **Rule 8.** A Python dependency arrives through `uv sync` with no setup line. A new tool or
  Dockerfile layer (the ComfyUI image layer, a sidecar) updates `scripts/dev-setup.sh` in the
  same PR.
- **Mocks first** (`reference/PROCESS.md`, GUI gate). Every new GUI surface gets three mocks and
  the owner's pick before it is built: the chat audio card, the set library, the table's player
  and music switch.
- **Licenses** are recorded in the catalog entry, like klein's Apache-2.0 note.

## 3. What gets built

- **Catalog, provisioning and driver.** The image catalog gains an audio kind (or `music_gen/`
  becomes a sibling; M0 decides) with an ACE-Step 1.5 turbo entry (and base, for lego and
  extract), measured `coload_gb`, and workflow templates. The ComfyUI driver learns to read
  `audio` outputs as well as `images`.
- **The editing route.** Repaint and lego through whichever of three routes M0 shows working:
  native ComfyUI nodes, the `ComfyUI-AceMusic` pack (our own image layer), or ACE-Step's own
  `acestep-api` as a sidecar on the same ROCm base (its own profile and install button).
- **Loop toolkit** (pure Python and numpy, no GPU; built, `music/loop.py`). Snaps a clip to
  whole bars at its BPM, crossfades the join (level held, whether the two sides are alike or not) into the audio that followed the
  loop's last bar, picks the bar-aligned start whose seam scores best (a level jump, a
  spectral jump, a click), and reads MP3 and writes FLAC through `soundfile` (bundled
  libsndfile). Rotating so the join sits mid-clip is left to the seam repair below, which needs
  it for the repaint window. Ogg Opus was dropped: FLAC is sample-exact, which a gapless loop
  needs.
- **The seam repair**, which uses both. Rotate, repaint the window around the join, rotate back,
  re-score, and retry once.
- **Intensity sets.** One mood (for example a starport) is a calm bed plus layers (tension,
  combat), all sharing BPM, key and bar length, so they play in sync. Layers come from lego over
  the bed, or from cover when a whole alternate version is wanted.
- **Storage.** A `generated_audio` table (one row per rendered clip: prompt, model, seed, BPM,
  key, bars, duration, blob key, status). A `music_sets` table with its layers, owned per game or
  per setting, and a queue that renders a set's pieces when memory allows. Both owner-only.
- **A per-game music switch** (owner, 2026-12-13): `rpg_games.music`, beside the `pictures`
  switch scene pictures already have, toggled the same way. Off means the GM is not offered
  `set_music`, nothing is queued for the game, and the player stays silent.
- **Jerv tools.** `generate_music` makes a one-off clip with a chat audio card. `make_loop` turns
  a clip, or a new prompt, into a seamless loop. `add_music_layer` adds a tension or combat
  layer to a loop. `build_music_set` queues a full set.
- **The table.** A looping Web Audio player on the play screen that fades layers on a bar line.
  A `set_music(mood, intensity)` tool for the GM (Vesper), beside `show_picture` in
  `rpg/runner.py`, plus the owner's override and mute.

## 4. Waves

**M0: Install path and spike.** Just enough plumbing to run the model with no terminal: the
ACE-Step catalog entry, the setup and sync scripts reading it, the driver reading `audio`
outputs, and the debug probe (`api/debug_image.py`) accepting an audio catalog model. Then, on the
box from the PWA and the debug API: install, render, and measure resident memory beside Qwen4,
render time per minute of audio, and quality on three ambient prompts (turbo, base, and XL if
it may fit). Try the three editing routes. Done when a 60 s instrumental renders on the box,
the measurements are written into §1 and §2, and the editing route is chosen in §3.

**M1: Render path and clip storage.** A music render service on the shared memory rules, the
`generated_audio` table with its RLS test, the chosen editing route built (templates, and the
image layer or sidecar if needed), and fakes for tests. Done when a render from the debug API
lands a `generated_audio` row and a playable blob, and repaint and lego run from it.

**M2: Loop toolkit.** The DSP module and the `soundfile` dependency, with fixture-based tests
(synthetic tones and noise, no model). Done at 100% on the seam scorer and bar math.

**M3: Seam repair and layers.** Repaint-the-seam, lego layers and cover variants on top of M1
and M2, with the seam-score retry. Done when a generated loop plays 10 minutes back to back with
no audible join, judged by the scorer and by the owner's ear.

**M4: Sets and the queue.** The `music_sets` store and its RLS test, the `rpg_games.music`
switch (store and API), and the queue that renders a set's pieces when memory allows, against a
fake renderer first. Done when a set's bed, queued through the API, renders on the box; its
layers join once M3 lands.

**M5: Jerv tools.** `generate_music`, `make_loop`, `add_music_layer`, `build_music_set`, and the
chat audio card (play, loop toggle, download) from its three mocks. Done when the owner asks
Jerv in chat for an ambient loop, and for a full set, and gets them.

**M6: The library and the table.** From three mocks each: a set library (per game or setting,
re-roll one layer, delete), and the play screen's layered player, the music switch beside the
pictures switch, and the owner's override and mute. `set_music` for the GM. Done when a session
plays with music that follows the GM's intensity calls, and turning the switch off silences it.

**M7: Later.** A house-sound LoRA trained on a few owner-picked tracks (ACE-Step trains one in
about an hour on 8 tracks on a 12 GB GPU). The Stable Audio 3 spike and catalog entry if it
runs on ROCm.

## 5. What can run in parallel

Four tracks start on day one. Each track's work belongs to a wave, so landing it ticks that
wave.

| Track | Waves | Needs | Can start |
|---|---|---|---|
| **A. Model and render** (backend, supervisor, deploy) | M0 → M1 | the box and the owner's install tap for M0's measurements | now |
| **B. Loop toolkit** (pure Python) | M2 | nothing, uses synthetic fixtures | now |
| **C. Screens** (frontend) | the three mock rounds for M5's audio card and M6's library and table, shown to the owner; then M6's layered player built against fixture loops | the owner's picks before any build | mocks now |
| **D. Sets and contracts** (backend) | M4: `music_sets`, the music switch, the queue on a fake renderer; plus the `set_music` and tool contracts M5 and M6 build on | the `generated_audio` row shape, agreed with track A at the start | now |

**Joins:**

- **M3** needs M1 and M2.
- **M4** finishes on the box once M1 lands (the queue's real renderer). Its layers need M3.
- **M5** needs M3 (loops and layers) and M4 (`build_music_set` queues a set), plus C's card pick.
- **M6** needs C's picks and player, M4's sets and switch, and real sets made through M5's tools
  or M4's queue. Until then it is tested on fixture loops.
- **M7** is independent once M1 lands.

The critical path is **M0 → M1 → M3 → M5 → M6**. M2 and M4 run beside it and must be done by
the time M3 and M5 need them. C's mocks should be picked before M5 starts so the card is not
the hold-up.

## 6. Non-goals

Vocals in the RPG's loops and sets (the launcher sings the owner's lyrics; the table's music
stays instrumental). Live, per-beat generation during play (the sets are made ahead). Music
leaving the box (no hosted music APIs). Training on owner-supplied copyrighted soundtracks
beyond the owner's own use.

## 7. Risks and open questions

- **ROCm on gfx1151.** ACE-Step is shown on AMD (the Ryzen AI and Radeon blog), not on this chip
  specifically. M0 decides.
- **Editing modes.** If neither native nodes nor the community pack give repaint and lego, the
  `acestep-api` sidecar adds a container with its own install path.
- **Memory beside klein.** Settled (2026-12-13, in the launcher's PR): a different warm ComfyUI
  model is freed before a render is admitted, since the render needs none of its weights. The
  same model warm is still kept, and the language model is never touched.
- **Quality for ambient.** Unmeasured on this box until M0. Stable Audio 3 is the fallback for
  pure texture.

## 8. Where it touches the code

- `backend/src/jbrain/image_gen/`: `render.py` (admission for audio models), `catalog.py`,
  `comfyui.py` (output parsing reads `images` only today), `workflows/`.
- `backend/src/jbrain/api/image_settings.py` (provisioning) and `api/debug_image.py` (probe).
- `scripts/comfyui-setup.sh`, `deploy/image-models-sync.sh`, and the `comfyui` service in
  `deploy/docker-compose.yml`, if it gains a build layer or a sidecar.
- `backend/src/jbrain/agent/imagemaketools.py` (the jerv tool pattern).
- `backend/src/jbrain/rpg/pictures.py`, `rpg/store.py` (the `pictures` switch) and
  `rpg/runner.py` (`show_picture`), the patterns for the table side.
- `scripts/dev-setup.sh` if a tool or image layer is added.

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
