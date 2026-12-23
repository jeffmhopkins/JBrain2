---
name: check_video
version: 24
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
Store a video page as a draft, lint it on the renderer and take a few stills, without
rendering. Give one of `html` (new page), `draft_id` with `edits` or `html` (a fix), or
`recipe` with `params`. Replies with the draft_id, lint findings, length and stills.

Write the page in the pad, never inline: `pad_write` it (in parts with `append`; repetitive
parts from `run_python` with `pad: true`), then `check_video html="pad:video.html"`. To fix:
`pad_read`, `pad_edit`, `check_video draft_id=... html="pad:video.html"`. Recipe and
`read_video` pages land in the pad too, so you edit the real text.

Page rules: root `<div id="root" data-composition-id="main" data-start="0" data-duration="S"
data-width="W" data-height="H">`; timed elements `class="clip"` with data-start and
data-duration, shown only inside that window: a crossfade between hand-timed clips needs
them to overlap by the fade, the outgoing one held under the incoming one until it is
opaque, or the cut dips to black. `vendor/gsap.min.js` in the head and one paused timeline
as `window.__timelines.main` (or CSS animations). No timers, Math.random, network or http links.
A script that throws stops there, so every tween after it never plays and the video pops
where it should fade; check_video reports it as a `page_error`. Ids hold no dots (a start time
like 12.97 makes `#cd12.97` a bad selector): number them, or use `getElementById`. A tween's
duration is a length (end minus start), never an end time.
A look over the whole frame goes on the root, never drawn in the page: `data-finish='{"grade":
"teal-orange", "grain": 0.3, "vignette": 0.4}'` is added as the frames are encoded, at almost no
cost, where an in-page grade, grain or vignette slows every frame. grade is a preset (neutral,
warm, cool, teal-orange, mono, faded, punchy) or {preset?, contrast, saturation, brightness,
warmth, tint, lift, gamma, gain}, lift/gamma/gain also as [r, g, b]; grain and vignette 0-1.
Fonts "Noto Sans", "DejaVu Sans", "DejaVu Serif" ("Noto Serif" fails). Assets only as
`assets/<name>` from video_assets. Audio plays only from an `<audio>` inside the root:
`<audio id="track" src="assets/<track>" data-start="0" data-duration="S" data-volume="1">`.
A page with none gets exactly that added; write your own to delay it, or `data-volume="0"`
for silence. Narration lines take `data-audio-group="voiceover"`. The mix is automatic at
build: every file is measured and gained to -16 LUFS, a loud stretch of music is faded down
ahead of time, music ducks under each voiceover line, and a limiter holds peaks under -1 dBTP,
so write `data-volume` only as a deliberate trim (0.5 = half as loud as the mix), never to
balance tracks by guess. Your own `data-automation` volume lane on an element replaces its
riding and ducking (e.g. a fade over the last 10 s); `data-mix="off"` on the root turns the
whole mix off. After a render, `video_status`'s `audio` gives the loudness and notes such as
"loud at 1:42".

Numbers come from a tool: one `run_python` call for every number the page needs (positions,
sizes, paths, timings, keyframes), copied in. Never estimate text width: lay text out with CSS
and let the stills show the fit.

Libraries (offline; load only what you use, after gsap): `vendor/gsap/<Plugin>.min.js` for
SplitText, DrawSVGPlugin, MorphSVGPlugin, MotionPathPlugin, CustomEase, CustomWiggle (after
CustomEase), Physics2DPlugin, TextPlugin, ScrambleTextPlugin (then `gsap.registerPlugin`);
`vendor/d3.min.js`; and `vendor/jb-fx.js` (`JBFX`): pure functions of t that follow the track
when there is one. Use JBFX for everything below; never redefine lerp, ease or noise or draw
a scope or bars by hand. Drawers take `(ctx, t, {x, y, w, h, ...})` inside
`JBFX.drawLoop(tl, (t) => ...)` on `JBFX.canvas(el)` (`glow(ctx, t, (ctx) => ..., {...})`); a
`colors` option takes one colour or a list. Filter and move helpers on one element
stack (grade first); tween your own filter on a wrapper. A `duration` option also takes `dur`,
and countUp, scramble, focusPull and letterbox take either; a title's, lower third's,
kinetic line's or montage's `dur` is its time on screen, never `duration`.
`slides` shows and hides its shots itself, so never animate their visibility;
`captions` clear a `letterbox` bar.
- scenes: `cutTimes(n, {on: "bar"|"beat"})`; `slides(tl, shots, {transition, duration,
  cuts})`, shots as elements, {el, start, dur, transition}, or `<div id="shots"
  data-shots="p1.png p2.png">` filled one full-frame shot per picture, then
  `slides(tl, "#shots", {cuts: [{start, dur, transition}]})`; each drifts. Transitions
  crossfade, push, wipe, zoom, flash, dip (`dipColor`), morph, whip, glitch, dissolve, iris,
  cut (hard), or a list (an unknown name is a crossfade); or a WebGL cut "gl:<Name>" (drawn from shot pictures, so keep text outside
  shots; `params` tunes it, colours "#ff8800" or [1,0.5,0]; ms per 1080p frame, keep slow
  ones rare): CrossWarp 40, Morph 54, LiquidFill 58, InkBleed 211, LuminanceMelt 57,
  WaterDrop 52, Ripple 40, HeatHaze 111, Refraction 259, Swirl 360, BurnThrough 54
  (`burnColor`), PerlinDissolve 43, Overexposure 31, DreamyZoom 40, GlitchDisplace 86,
  GlitchMemories 68, StripDatamoshGlitch 230, VhsTracking 138, TvStatic 33, Pixelize 34,
  KickSnare 612, Shockwave 60, ImpactFrames 210, SpeedLines 46, LightningFlash 409 (`color`),
  LensFlare 220 (`color`), Kaleidoscope 80; `glCut(tl, from, to, {name, start, duration,
  params})`; `fadeIn(tl, {duration, color})`, `fadeOut` (picture only; the `<audio>` takes
  `data-fade-out`), `hueCycle(el, tl, {period})`;
- camera: `kenBurns(el, tl, {start, duration, from/to: {scale, x, y}, zoom})` (x, y percent;
  slides already drifts its shots), `shake(el, tl, {on, at, amount, decay, seed})`,
  `parallax([back..front], tl, {x, y, zoom})`, `focusPull(el, tl, {from, to, start, dur})`,
  `letterbox(tl, {ratio: 2.39, at, until})`, `spin(el, tl, {turns, zoom})`, `coverScale`;
- finish: `grade(el, {look: warm|teal-orange|noir|vintage|vivid|cool, strength})`,
  `bloom(el, {strength})`, `chromatic(el, tl, {on, at, amount})`; drawers `filmLook(ctx, t,
  {weave: el})`, `lightLeak`, `beatFlash(ctx, t, {on})`, `grain`, `vignette`, `scanlines`;
- beat cuts: `zoomPunch(el, tl, {on, at, amount, decay, flash})`, `stutter(el, tl, {on, at,
  len, rate, amount})`, `montage(tl, pictures, {layout: split|3col|2x2|3x3, start, dur, on})`;
- shader looks: `shaderLook(shots, tl, {look, on, every, at, decay, band, amount})` on a shot
  holding a picture (one look per shot; dropped during a gl cut): hits shockwave, zoomBlur,
  rgbSplit, glitch, twist, bulge, pixelate; held styles halftone, crt, kaleido, mirror,
  mirrorV, quad;
- 2.5D: `data-depth` on an img (or the data-shots element) makes a depth map, then
  `depthParallax(shots, tl, {move: dolly|pan|rise|orbit, amount, focus, start, dur})` (focus 0 far to 1 near stays still);
  stills only, up to 12 a video, no shaderLook on the same shot;
- audio: `react(el, tl, {prop: scale|brightness|glow|opacity|blur, band: bass|mid|high|level,
  amount})`, `spectrum(ctx, t, {style: bars|ring|wave, colors, gain, floor})`,
  `oscilloscope` (wave|lissajous), `waveform`, `meter`, `graticule`, `onBeats`/`onBars(tl,
  (time, i) => gsap.to(...))` (return `gsap.to`, never `tl.to`), `pulse(el, tl, {on})`,
  `band(t, "bass")`, `bands(t, n)`, `level(t)`;
- text: `kinetic(el, tl, {style: pop|slide|wave|blur|typeOn|stomp|slot|drop|flip|stretch,
  start, dur, on})`, `karaoke(el, tl, {times, style: "sweep"})`, `captions(tl, [{text, start,
  dur}], {style: box|shadow, kinetic, on})`, `lyrics(tl, {style, sections, kinetic, on})`
  (sung lines timed from the audio: never type lyric times), `titleCard(tl, el, {start, dur,
  style: rise|fade|zoom|track})`, `endCard(tl, el, {dur, style})`, `lowerThird`, `countUp(tl,
  el, {from, to, start, dur, decimals, prefix})`, `scramble`, `typewriter(el, tl, {start,
  cps})`, `fitText(el)`;
- looks: `particles(ctx, t, {kind: embers|snow|stars|bokeh|dust})`, `synthGrid`, `beams`,
  `noiseWash(ctx, t, {colors})`, `glow`, `clear(ctx)`;
- maths: `lerp`, `clamp`, `ease(x, name)`, `mix`, `palette(colors, u)`, `fbm`, `noise1`,
  `noise2`, `hash`, `rng(seed)`.

    <script src="vendor/gsap.min.js"></script><script src="vendor/jb-fx.js"></script>
    ... <div id="shots" data-shots="p1.png p2.png p3.png"></div><div id="fx"></div>
    <audio id="track" src="assets/song.mp3" data-start="0" data-duration="30"
    data-volume="1" data-fade-out="2"></audio>
    <script>const tl = gsap.timeline({paused: true}); window.__timelines = {main: tl};
    tl.to({}, {duration: 30}, 0); const cuts = JBFX.cutTimes(3, {to: 30});
    JBFX.slides(tl, "#shots", {transition: "crossfade", cuts: [{}, {transition: "dip"}, {}]});
    JBFX.captions(tl, [{text: "Six a.m.", start: cuts[0] + 0.5, dur: 4}]);
    JBFX.grade("#root", {look: "warm", strength: 0.7}); JBFX.fadeIn(tl); JBFX.fadeOut(tl);
    const fx = JBFX.canvas("#fx"); JBFX.drawLoop(tl, (t) => { JBFX.clear(fx);
      JBFX.filmLook(fx, t); JBFX.vignette(fx); });</script>

There is no set count of revisions, drafts or stills: take stills again after a change you
need to see, and render once the page looks right. When fixes stop converging, render the
draft as it is or use a recipe, and tell the owner which.
