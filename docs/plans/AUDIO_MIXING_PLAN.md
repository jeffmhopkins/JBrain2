# Audio mixing for generated videos: loudness, riding, ducking, a limiter, and a check

> **Status:** In progress · **Last verified:** 2026-12-29 (a page's audio reactions read a master out of every song it plays, §Several songs; prior: 2026-12-28) — M0 measured, M1 and M2 built in one PR (`video/mix.py`, the `audio_check` column, the card's sound line); M3 is tuning real videos on the box · **Waves:** M0✅ M1✅ M2✅ M3◻️

Jeff (2026-12-21): "We need to add audio effects for video generation capability. Specifically
looking for compression, agc, ducking, mixing over time etc. This way we can generate a
background music, and verify it never gets too loud and if it does in some places even do
transitions of volumes over time … And ducking for background music to the narration."

## 1. The finding: the mixer already exists, we just don't use it

The pinned renderer, HyperFrames 0.10.44 (`deploy/videorender/package.json`), ships a real
mixer. Preview and render run the same graph, and every control is an attribute on the
`<audio>` element (read from the package's own `skills/media-use/references/mixing.md` and
`dist/chunk-BLL4RSLU.js`):

| Need | HyperFrames feature |
| --- | --- |
| Static level | `data-volume` (1 = 0 dB, up to +12 dB) |
| Fades | `data-fade-in`, `data-fade-out` |
| Volume over time | `data-automation` volume lane: up to 512 points, a `curve` per segment, multiplied on top of `data-volume` |
| Compression, limiting | `data-fx-chain`: `compressor` (threshold, ratio, attack, release, knee, makeup, mix), `limiter`, `truepeak` (lookahead, dBTP ceiling), `gate`, `gain`, EQ (`highpass`, `peaking`, shelves) |
| Buses | `data-audio-group` + `<hf-audio-group id>`: one fx chain, volume and automation for a whole group (voiceover, music, sfx) |
| Master bus | a `data-fx-chain` on the root `data-composition-id` element runs on the summed mix before encode |
| Spectral ducking | "carve": dips only the bands the voice uses in the bed (`skills/media-use/audio/scripts/carve.mjs`, ffmpeg-based) |
| Loudness match | `hyperframes normalize-audio --lufs=-16` / `--reference`: measures and writes a static `data-volume` |

What JBrain uses today (`backend/src/jbrain/video/recipes.py` `_audio`): the track at
`data-volume="0.9"`, a fade-out when the video ends before the music, and a fixed duck lane
to 0.35 around each narration line. Nothing knows how loud anything is, nothing limits the
master, and nothing measures the finished MP4. A user MP3 mastered at -8 LUFS and a Kokoro line
at about -20 LUFS get the same treatment.

**So the decision (owner, 2026-12-21: "go ahead and build this") is: don't build DSP.** Measure, compute the right attributes on the
api side, let HyperFrames do the processing, and measure the result.

## 2. Design

### A. Measure every input (api, `jbrain/video/loudness.py`)
At asset upload/assembly, run ffmpeg's `ebur128=peak=true` (the reference BS.1770
implementation, already on PATH in the api) over each track and narration line, reading the
10 Hz metadata. Store per asset: integrated LUFS, loudness range (LRA), true peak, and the
short-term (3 s) loudness curve at 2 Hz. It lives beside `audio_data.py`'s analysis and is
cached by sha, so a 10-minute track is measured once (about 2 to 4 s on the box).

### B. Gain staging (static)
Each clip's `data-volume` is set from its measurement, not a constant:
- Narration lines to the program target (default **-16 LUFS**, see §4).
- Music, where it plays alone, to the same target.
This alone fixes most "too loud / too quiet" between sources.

### C. The ride lane: offline AGC, "transitions of volume over time"
A live AGC can only react. We know the whole track ahead of time, so we compute a gain curve
instead and write it as the music's volume lane:
1. From the short-term curve, gain needed = target - loudness, clamped to a window: cut as
   much as needed above **target +2 LU**, boost at most **+4 dB**, never boost below -45 LUFS
   (so intros, outros and silence aren't pulled up).
2. Smooth with look-ahead: a cut starts ramping about 1.5 s before the loud passage, and
   recovers over about 3 s. Ramps are slow enough to sound like a mix engineer riding a fader,
   not pumping.
3. Decimate to points where the gain changes by 0.5 dB or more (well under the 512 cap; a
   3-minute track is typically 20 to 60 points).
This is the "verify it never gets too loud, and if it does, fade it down there" ask, done
deterministically and visible as data Jerv and the check can read.

### D. Ducking under narration
Replace the fixed 0.35 with a depth computed from the measurements: under speech, the bed
sits **12 LU** below the voice's short-term loudness (setting: light 9, normal 12, deep 18).
Attack starts 0.3 s before the line, release 0.8 s after, and gaps under 1.5 s between
lines stay ducked so it doesn't pump between sentences. The duck multiplies into the same
lane as the ride (one lane per element, which is what HyperFrames allows).
Carve (spectral dip) is an optional extra on top in M3: it keeps more music under the voice
at the same intelligibility, but it runs a node script over the project, so the spike prices it.

### E. Buses and the master chain
- `voiceover` bus: highpass 80 Hz, a gentle compressor (3:1 at -20 dB, 10 ms / 150 ms) so
  lines sit evenly. Kokoro is already even, so this mostly helps owner-supplied voice clips.
- `music` bus: carries the ride + duck lane and nothing else.
- Master (root element): a slow glue compressor (2:1, threshold just above target, 30 ms /
  300 ms), then a **true-peak limiter at -1 dBTP**. This is the hard "never too loud"
  guarantee, whatever a hand-written page does.

### F. Verify after the render (sidecar, `server.py` `_deliver`)
After encode, run `ebur128=peak=true` on the MP4's audio. Return with the job: integrated
LUFS, LRA, max short-term, max momentary, true peak, and the worst 3 s window's time. The api
flags the video when integrated is off target by more than 1 LU, true peak is above -1 dBTP,
or any short-term window is more than 4 LU over target, and puts the numbers on the render
card and in `video_status`, so Jerv sees "loud at 1:42" and can fix it in words. This is a
post-render step, so it doesn't touch the page check that PR 2518 is changing (only
`check_video.tool`'s version number may collide).

### G. What Jerv sees and controls
- Default on: every recipe and every hand-written page gets A to E at `build_project`, unless
  an element already carries its own `data-automation` / `data-fx-chain`, or the page says
  `data-mix="off"`.
- One small option on `make_video` and the recipes: `mix: {target: "web" | "standard" |
  "quiet", duck: "light" | "normal" | "deep", ride: true}`.
- `check_video` prints the measured level per audio element and the planned lane in one line
  each, so "bring the music up for the outro" or "fade out over the last 10 s" are edits Jerv
  can make by adding a lane point.

## 3. Waves

| Wave | Scope | Done when |
| --- | --- | --- |
| **M0** spike | On the pinned 0.10.44 CLI in the sidecar image: confirm a master `data-fx-chain` with `truepeak`, a group bus with a compressor, and a 60-point volume lane all render (not only in Studio). Time the fx chain on 10 min of audio at 4 workers. Run carve.mjs once. | numbers recorded here; any feature that doesn't render gets an ffmpeg fallback named (`acompressor`, `alimiter`, `volume` expression) |
| **M1** levels + guard | `loudness.py` measurement with its table/blob refs and RLS test; static gain staging; voiceover/music buses; master compressor + true-peak limiter; post-render measurement on the job and card | a track at -8 LUFS and Kokoro narration come out at target ±1 LU, true peak ≤ -1 dBTP, in tests (fixtures, faked renderer) and one real render |
| **M2** ride + duck | the ride lane and computed duck depth, merged into one lane; `mix` option; `check_video` level lines | a test track with a loud chorus rides down there with no short-term window over target +2 LU; narration-under-bed ratio is 12 ±2 LU |
| **M3** tuning | carve if M0 says it's cheap; real asks through the debug console (narrated story, music video, hand-written page) | Jeff hears them on his phone and signs off on the defaults |

## 4. Defaults (proposed 2026-12-21, taken with the owner's go-ahead)
1. **Loudness target -16 LUFS integrated, -1 dBTP** (`mix.TARGET_LUFS`, `CEILING_DBTP`): right
   for phones and JShare, close to Apple/podcast norms. -14 matches YouTube and leaves less
   room for dynamics; -23 is broadcast and plays quiet on a phone.
2. **Duck depth 12 LU** under the voice (`DUCK_LU`), never lighter than 4 dB, never deeper
   than 30.
3. **On by default for every page**, recipes and hand-written alike, with `data-mix="off"` as
   the opt-out, since the limiter is the only guarantee against a page that sets
   `data-volume="3"`.

## 5. As built (2026-12-21)

**M0, measured** on the pinned HyperFrames 0.10.44 CLI in a 4-core cloud sandbox:
- A master `data-fx-chain` on the root (compressor, then `truepeak` at -6 dBTP in the test)
  rendered: ffmpeg's meter read the MP4's true peak at exactly -6.0 dBTP from a 0 dBFS source.
- A `<hf-audio-group id="voiceover">` bus with highpass and compressor renders, and a
  four-point volume lane took the bed from 1 to 0.1 on time.
- Cost: 10 minutes of audio mixed in 20 s plain and in 74-78 s with the master and voice
  chains, so about 6 s per minute of video on top of the render. The lane costs nothing
  measurable. Carve was not tried; it stays an M3 option.

**M1 + M2, built** in `backend/src/jbrain/video/mix.py`:
- `measure_bytes` runs `ebur128=peak=true:framelog=verbose` and reads the summary and the 100 ms
  short-term log (`parse_ebur128`), remembered by content so a draft, its strip and its full
  render measure a track once.
- `apply_mix` runs in `render.build_project` after the track is added and before the audio
  scripts, so every render, draft and strip of every page is mixed. `mix_page` is pure and
  covers gain staging, riding (window target -4 to +1.5 LU, lift at most 6 dB, cut at most
  18, never over silence), ducking (lines closer than 1.5 s stay ducked), the `voiceover` bus
  and the master chain (glue compressor 2:1 at -10 dB, true-peak limiter at -1 dBTP).
- A clip whose bed couldn't be measured still ducks, at the old fixed depth (-9 dB), and is
  still bussed and limited. A sound effect under 6 s is left as written.
- The recipes no longer write their own duck lane, and play the track at 1, not 0.9.
- After the render the api measures the stored MP4 (`VideoRenderService._sound`) into
  `generated_videos.audio_check` (`audio_check`: `lufs`, `true_peak_dbtp`, `lra`,
  `loudest_lufs` and its time, `ok`, `notes`). `video_status` carries it as `audio`; the card
  shows the loudness and a "Sound: …" line when it isn't ok. A failed reading costs the card
  that line, never the video.
- Jerv's `check_video` (v22) and `video_status` (v2) say the mix is automatic, `data-volume` is
  a trim, a page's own lane replaces riding, and what to do when `audio` isn't ok.

On a synthetic 40 s test (a pink-noise bed with a 10 LU louder chorus, two narration lines),
the mix rode the chorus down 3.9 dB ahead of it, ducked under both lines, and the output's
LRA fell from 12.5 to 9.0 LU with peaks at -4.1 dBFS. Real speech and music are M3.

**Review fixes (same PR).** Two review agents found, and tests now pin: the meter reads
only media demuxers (`media.AV_FORMATS`, so an upload can't be an HLS or concat list that opens
other files) and at most 30 minutes of a file; a reading under ffmpeg's gate (-70 LUFS, a line
under 400 ms) counts as unmeasured, not as quiet; a gain never lifts a file's true peak more
than 6 dB past the ceiling; a muted line ducks nothing; `<audio>` before the root is left alone
so the root's rewrite stays whole; one loud frame makes a shallow dip, not a full cut; and
`data-playback-start` trims like `data-media-start`.

**Known limits.** `data-start` is read as composition time, so audio inside a nested
sub-composition, or a bed inside an `<hf-audio-group>` bus (one automation clock for the
group), would get its duck spans misplaced; recipes and Jerv's pages use neither today.

**Crossfading repeats (2026-12-28).** Jeff: a generated track fades in and out, and a video
longer than it repeated the track back to back, so every repeat sat through a long fade-out and
fade-in. Now:
- `music.levels.body_span` finds a track's body, where its fade-in has finished and its
  fade-out begins (the 1 s average within 3 dB of its 70th-percentile level). `video_assets`
  stores it as the track's `body_s` and says it in words, with how to repeat the track.
- `mix._crossfade` takes every pair of beds laid back to back (within 1 s) and overlaps them
  inside the music: the earlier one stops where its fade-out would begin, the later one starts
  past its fade-in, and the two cross on equal-power curves (4 s by default) written into each
  bed's volume lane, so the level holds. Where the track's bars are known (the manifest's
  downbeats, passed by `render.build_project`), both sides of the crossfade start on a bar so the
  two plays are in step. The later copy runs longer to keep the music's end where the page had
  it; when its file runs out, the mix adds one more play, so a chain of repeats still reaches the
  video's end. The first bed's fade-in and the last one's fade-out are left alone.
  `data-crossfade="S"` (0.5-15 s) on the later bed sets the overlap, `"off"` keeps the join; an
  overlap the page wrote itself is its own, and a short sound effect at a join is not a seam.
  A join that can't crossfade (turned off, a song that couldn't be measured) follows the play
  before it straight on, so a moved play never leaves a hole. A seam passes over at most 20 s of
  either song as fade; more than that under the body is the song's own quiet music. A seamless
  loop (no fade at either side of the join, as `make_loop` writes them) and a song with under
  12 s of body keep their joins as written.
- The recipes and `with_track` play the track again, back to back, for as long as the video
  outruns it, so the mix crossfades their repeats too. The slideshow's cut grid past the first
  play continues the track's bar spacing, which the bar-aligned seams keep close to in step.
  Effects that react to the music's loudness and bands (`window.__audio`) read the master out
  (below), so every repeat drives them as it is heard.

**Several songs in one video (2026-12-28).** `video_assets more_audio` gathers up to five songs
to follow the soundtrack, named `track2…` (beats, bars, `body_s` and its own audio data measured
like the track). The recipes and `with_track` play them in turn and round again, a recipe's untold
length runs through all of them (the spectrum's too, since 2026-12-29), and the mix crosses each
song into the next on its own bars.

**The master out (2026-12-29).** A page's audio reactions used to read the soundtrack's own
analysis alone, so with two songs back to back the bars froze on the first song's last frame from
the moment it ended, and jerv hand-rolled a spectrum in `run_python` that looked far less
reactive (owner, on the box). Now `video/master.py` runs at build, right after the mix: unless the
page plays only the soundtrack, once from 0 s, it decodes every `<audio>` element the page plays,
sums them as the mix left them (start, media start, rate, volume, lane, fades) into one mono
signal, and analyzes that as `audio/audio-data.js`. Beats, bars and sung lines are not found again
in the mix: each song's own are laid out where the page plays it, two overlapping plays handing
over halfway through their crossfade. A master that can't be made keeps the soundtrack's data.

**M3, next:** real asks through the debug console (a narrated story over an ACE-Step track,
an owner MP3 music video, a hand-written page), heard on the owner's phone, and carve if it
earns its cost.
