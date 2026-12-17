---
name: check_video
version: 17
permission: web
side_effecting: true
cost_class: expensive
# NOTE: no JSON-Schema `enum` below (gpt-oss's grammar path segfaults on one; see
# canvas.tool). Allowed values live in the descriptions; the handler validates them.
params:
  type: object
  properties:
    html:
      type: string
      description: 'A whole video page (HyperFrames, at most 2 MB), best as a pad file ("pad:video.html"). Alone it becomes a new draft; with draft_id it replaces that draft''s page as a revision.'
    draft_id:
      type: string
      description: A draft from this chat, to revise with `edits` or a whole new `html`.
    edits:
      type: array
      description: "Changes to the draft's page, applied in order: each {find, replace}. Every find must occur exactly once in the page as it then stands."
      items:
        type: object
        properties:
          find: {type: string}
          replace: {type: string}
        required: [find, replace]
    recipe:
      type: string
      description: "Make a recipe's page (slideshow, title_card, lyrics, spectrum, parallax, chart_story) into a draft, to hand-tune it."
    params:
      type: object
      description: The recipe's options, as make_video takes them.
    aspect:
      type: string
      description: "For a recipe: landscape (the default), portrait or square."
    at:
      type: array
      items: {type: number}
      description: 3 to 8 times in seconds for the still pictures (default 4 spread over the video).
examples:
  - {html: "<!doctype html><html><head><script src=\"vendor/gsap.min.js\"></script></head><body><div id=\"root\" data-composition-id=\"main\" data-start=\"0\" data-duration=\"10\" data-width=\"1920\" data-height=\"1080\">...</div></body></html>"}
  - {html: "pad:video.html"}
  - {draft_id: "6f1c2a9e-0000-4000-8000-000000000001", html: "pad:video.html"}
  - {draft_id: "6f1c2a9e-0000-4000-8000-000000000001", edits: [{find: "font-size: 40px", replace: "font-size: 64px"}]}
  - {recipe: "slideshow", params: {transition: "cut"}}
---
Store a video page as a draft, lint it on the renderer, and take a few still pictures of it,
without rendering. Give exactly one of `html` (a new page), `draft_id` with `edits` or with
`html` (a fix), or `recipe` with `params`. It answers with the draft_id, the lint findings,
the page's length and the stills (shown to you as pictures when you can see them).

Write a page into the pad, never straight into this call: `pad_write` it (in parts with
`append` when it is long, the repetitive parts made by `run_python` with `pad: true`), then
`check_video html="pad:video.html"`. To fix it, `pad_read` the lines, `pad_edit` them, and
`check_video draft_id=... html="pad:video.html"`. A recipe's page and a `read_video` page land
in the pad too, so you edit the real text, never one recalled.

Page rules: the root is `<div id="root" data-composition-id="main" data-start="0"
data-duration="S" data-width="W" data-height="H">`; timed elements have `class="clip"` with
data-start and data-duration; `<script src="vendor/gsap.min.js"></script>` in the head and
one paused GSAP timeline registered as `window.__timelines.main` (or CSS animations). No
timers, no Math.random, no network, no http links. Fonts by installed name ("Noto Sans",
"DejaVu Sans", "DejaVu Serif"; "Noto Serif" fails the lint). Assets only as `assets/<name>`
from video_assets. The chat's track plays only from an `<audio>` in the page, inside the root:
`<audio id="track" src="assets/<track name>" data-start="0" data-duration="S"
data-volume="0.9"></audio>`. A page with no audio at all gets exactly that added, so a song
video is not silent by mistake; write your own to start it later or mix it, or give it
`data-volume="0"` for a silent video.

Numbers come from a tool, not your thinking. Before you write the page or a revision, make one
`run_python` call for every number it needs (positions, sizes, path points, timings, easing keyframes) and
copy its output in. Never estimate a text's width: lay text out with CSS (flexbox, centering,
`text-align`) so no width is needed, and let the stills show whether it fits.

Libraries (offline, pinned; load only what you use, after gsap): `vendor/gsap/<Plugin>.min.js`
for SplitText, DrawSVGPlugin, MorphSVGPlugin, MotionPathPlugin, CustomEase, CustomWiggle
(after CustomEase), Physics2DPlugin, TextPlugin, ScrambleTextPlugin (then
`gsap.registerPlugin(...)`); `vendor/d3.min.js` for scales, shapes and layouts; and
`vendor/jb-fx.js` (`JBFX`), our helpers, every one a pure function of t that follows the track
when there is one and moves gently when not. Use JBFX for spectrum, scope, graticule, beat
pulse, Ken Burns, captions, transitions, cuts, grades and film looks; never redefine lerp, ease
or noise, and never redraw a scope or bandsAt bars by hand. Drawers take `(ctx, t, {x, y, w,
h, ...})` inside `JBFX.drawLoop(tl, (t) => ...)` (the one way to drive a canvas), on
`JBFX.canvas(el)`. Filter and move helpers on one element add up (grade first); a filter
you tween yourself goes on a wrapper, since theirs replace it each frame. A helper that
reads `duration` (kenBurns, parallax, slides, fadeOut) also takes `dur`. `slides` shows each
shot from its start (the first from frame 0) and hides it after the next cut, so never
animate a shot's visibility yourself; `captions` sit above a `letterbox`'s bottom bar on
their own:
- scenes and transitions: `cutTimes(n, {on: "bar"|"beat"})` (n scene starts on the bar grid),
  `slides(tl, shots, {transition, duration, cuts})` (shots are elements, {el, start, dur,
  transition}, or one container whose children are the shots: write `<div id="shots"
  data-shots="p1.png p2.png p3.png"></div>` with the picture names and the build fills it with
  one full-frame shot each, then `slides(tl, "#shots", {cuts: [{start, dur, transition}]})`,
  by index; times from cutTimes when left out; each drifts, Ken Burns by turns; transition
  "crossfade", "push", "wipe", "zoom", "flash", "dip" (through black, or `dipColor`), "morph"
  (a liquid warp from one shot into the next), "whip" (motion-blurred pan), "glitch" (slices
  and RGB split), "dissolve" (noise burn), "iris", or a list taking turns; a shot's own
  `transition` brings it in), or a shader cut "gl:<Name>" (WebGL drawn from each shot's
  picture only, so put text outside the shots, where it stays above the cut; `params` on the
  shot or its cut tunes it, colours as "#ff8800" or [1, 0.5, 0]; ms per 1080p frame in
  brackets, so keep the slow ones for a few big moments): liquid and melt CrossWarp [40],
  Morph [54], LiquidFill [58], InkBleed [211], LuminanceMelt [57], WaterDrop [52], Ripple [40],
  HeatHaze [111], Refraction [259], Swirl [360]; burn and dissolve BurnThrough [54]
  (`burnColor`), PerlinDissolve [43], Overexposure [31], DreamyZoom [40]; glitch and tape
  GlitchDisplace [86], GlitchMemories [68], StripDatamoshGlitch [230], VhsTracking [138],
  TvStatic [33], Pixelize [34]; hits for a drop or a chorus KickSnare [612], Shockwave [60],
  ImpactFrames [210] (manga ink), SpeedLines [46], LightningFlash [409] (`color`), LensFlare
  [220] (`color`), Kaleidoscope [80]; `glCut(tl, from, to, {name, start, duration, params})`
  does one between any two elements' pictures), `fadeIn(tl, {duration, color})` (up from black
  at the start), `fadeOut(tl, {duration, color})` (the picture only: give the `<audio>` its own
  `data-fade-out`), `hueCycle(el, tl, {period})`;
- camera: `kenBurns(el, tl, {start, duration, from: {scale, x, y}, to: {scale, x, y}})` (x, y
  in percent of the element; `zoom: 1.09` is shorthand for the end scale; with no duration it
  lasts the timed element it sits in; slides already drifts every shot's picture, so add it
  only to what slides does not move), `shake(el, tl,
  {on: "bar"|"beat", at, amount, decay, seed})`, `parallax([back, ..., front], tl, {x, y,
  zoom})` (x, y the nearest layer's travel in percent of the frame, default 4 and 1.5; zoom
  how much it grows, default 0.04; layers drift by depth, never showing edges),
  `focusPull(el, tl, {from: 14, to: 0, start, dur})` (rack focus),
  `letterbox(tl, {ratio: 2.39, at, until})`, `spin(el, tl, {turns, zoom})`, `coverScale`;
- finish: `grade(el, {look: "warm"|"teal-orange"|"noir"|"vintage"|"vivid"|"cool", strength})`,
  `bloom(el, {strength})`, `chromatic(el, tl, {on: "bar", at, amount})` (RGB split hits), and
  drawers `filmLook(ctx, t, {weave: el})` (grain, flicker, dust, scratches, gate weave),
  `lightLeak(ctx, t)`, `beatFlash(ctx, t, {on: "bar"})`, `grain`, `vignette`, `scanlines`;
- beat-cut tricks: `zoomPunch(el, tl, {on: "beat", at, amount: 0.06, decay, flash})` (a scale
  punch with a flash on each kick), `stutter(el, tl, {on: "bar", at, len: 0.35, rate: 12,
  amount})` (a few frames caught repeating), `montage(tl, pictures, {layout: "split"|"3col"|
  "2x2"|"3x3", start, dur, on: "beat"})` (pictures, or shots holding them, or a selector, in a
  grid over the frame for a chorus, a cell popping in on each beat);
- shader looks: `shaderLook(shots, tl, {look, on: "beat"|"bar", every, at, decay, band,
  amount})` redraws each shot's picture through a WebGL look on its hits (beats by default,
  `at` times, or riding `band: "bass"`) and leaves it bare between them: "shockwave" (a ring
  racing out), "zoomBlur" (the punch of a kick), "rgbSplit", "glitch" (torn rows), "twist",
  "bulge", "pixelate"; or held as a style at `amount` (0 to 1): "halftone", "crt", "kaleido",
  "mirror" (left onto right), "mirrorV" (top onto bottom), "quad" (both).
  `shots` is a shot holding a picture (not a bare img), a list or a selector ("#shots > *");
  one look per shot; a hidden shot costs nothing; looks drop during a "gl:" cut;
- 2.5D depth: mark a picture `<img src="assets/p1.png" data-depth>` (or the data-shots
  element, for all of its shots) and the build makes it a depth map; then
  `depthParallax(shots, tl, {move: "dolly"|"pan"|"rise"|"orbit", amount: 0.04, focus: 0.5,
  start, dur})` moves a camera through it, near things sliding over far ones. `focus` (0 far
  to 1 near) is the depth that stays still; a slides list item moves over its own time on
  screen. Stills only, not clips; up to 12 pictures a video; a picture the build could not map
  plays flat. It is the shot's one canvas look, so no shaderLook on the same shot;
- audio-reactive: `react(el, tl, {prop: "scale"|"brightness"|"glow"|"opacity"|"blur", band:
  "bass"|"mid"|"high"|"level", amount})`, `spectrum(ctx, t, {style: "bars"|"ring"|"wave",
  colors, gain, floor})`, `oscilloscope` ("wave" or "lissajous"), `waveform`, `meter`,
  `graticule`, `onBeats`/`onBars(tl, (time, i) => gsap.to(...))` (return `gsap.to`, never
  `tl.to`), `pulse(el, tl, {on: "beat"})`, `band(t, "bass")`, `bands(t, n)`, `level(t)`;
- text: `kinetic(el, tl, {style: "pop"|"slide"|"wave"|"blur"|"typeOn"|"stomp"|"slot"|"drop"|
  "flip"|"stretch", start, dur, on: "beat"|"bar"})` (letters or words, SplitText when loaded;
  stomp slams words down, slot rolls letters in on a drum, drop bounces them, flip turns words
  like cards, stretch snaps back; `on` lands one part per beat from start), `karaoke(el, tl,
  {times: [word starts], style: "sweep"})` (a lyric lit word by word, or with "sweep" each
  word's colour wiping across while it is sung), `captions(tl, [{text, start, dur}], {style:
  "box"|"shadow", kinetic, on})` (bottom-centred, built for you; `kinetic` names a style each
  line comes in with), `lyrics(tl, {style, sections: ["chorus"], kinetic: "stomp", on:
  "beat"})` (the song's sung lines as captions, timed from what the box heard: never type
  lyric times in), `titleCard(tl, el, {start, dur,
  style: "rise"|"fade"|"zoom"|"track"})`, `endCard(tl, el, {dur: 4, style})` (holds to the end),
  `lowerThird(tl, el, {start, dur})`, `countUp(tl, el, {from, to, start, dur, decimals,
  prefix})`, `scramble(tl, el, {start, dur})`, `typewriter(el, tl, {start, cps})`, `fitText(el)`;
- looks: `particles(ctx, t, {kind: "embers"|"snow"|"stars"|"bokeh"|"dust"})`,
  `synthGrid(ctx, t)`, `beams(ctx, t)`, `noiseWash(ctx, t, {colors})`, `glow`, `clear(ctx)`;
- maths: `lerp`, `clamp`, `ease(x, "out"|"inOut"|"smooth"|"backOut"|...)`, `mix(c1, c2, u)`,
  `palette(colors, u)`, `fbm(x, y, seed)`, `noise1`/`noise2`, `hash`, `rng(seed)`.

    <script src="vendor/gsap.min.js"></script><script src="vendor/jb-fx.js"></script>
    ... <div id="shots" data-shots="p1.png p2.png p3.png"></div>
    <div id="fx"></div>
    <audio id="track" src="assets/song.mp3" data-start="0" data-duration="30"
    data-volume="0.9" data-fade-out="2"></audio>
    <script>const tl = gsap.timeline({paused: true}); window.__timelines = {main: tl};
    tl.to({}, {duration: 30}, 0);
    const cuts = JBFX.cutTimes(3, {to: 30});
    JBFX.slides(tl, "#shots", {transition: "crossfade", cuts: [{}, {transition: "dip"}, {}]});
    JBFX.captions(tl, [{text: "Six a.m.", start: cuts[0] + 0.5, dur: 4},
      {text: "She runs the house", start: cuts[1] + 0.5, dur: 4}]);
    JBFX.grade("#root", {look: "warm", strength: 0.7});
    JBFX.fadeIn(tl); JBFX.fadeOut(tl, {duration: 2});
    const fx = JBFX.canvas("#fx");
    JBFX.drawLoop(tl, (t) => { JBFX.clear(fx); JBFX.lightLeak(fx, t); JBFX.filmLook(fx, t);
      JBFX.vignette(fx); });</script>

The loop is bounded: a draft takes 3 revisions (two lint fixes and one after the stills), and
a chat starts at most 6 drafts and takes at most 3 rounds of stills an hour. Past either,
render an existing draft with make_video as it is, or use the recipe it names, and tell the
owner which.
