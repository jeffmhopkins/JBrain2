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
      description: 'A whole video page (HyperFrames, at most 2 MB), best as a pad file ("pad:video.html"), which the draft then follows. Alone it becomes a new draft; with draft_id it replaces that draft''s page as a revision.'
    draft_id:
      type: string
      description: A draft from this chat. Alone, it stores and checks the draft's pad file as it now stands (after your pad_edit); with `edits` or a whole new `html`, it revises it.
    edits:
      type: array
      description: "Changes to the draft's page, applied in order: each {find, replace}. Every find must occur exactly once in the page as it then stands. They are saved to the draft's pad file too."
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
    reference:
      type: boolean
      description: "true alone: answers the full JBFX reference (every helper's options, the transitions and looks, a worked page) and stores nothing."
    at:
      type: array
      items: {type: number}
      description: 3 to 8 times in seconds for the still pictures (default 4 spread over the video).
examples:
  - {html: "<!doctype html><html><head><script src=\"vendor/gsap.min.js\"></script></head><body><div id=\"root\" data-composition-id=\"main\" data-start=\"0\" data-duration=\"10\" data-width=\"1920\" data-height=\"1080\">...</div></body></html>"}
  - {html: "pad:video.html"}
  - {draft_id: "6f1c2a9e-0000-4000-8000-000000000001"}
  - {draft_id: "6f1c2a9e-0000-4000-8000-000000000001", edits: [{find: "font-size: 40px", replace: "font-size: 64px"}]}
  - {recipe: "slideshow", params: {transition: "cut"}}
  - {reference: true}
---
Store a video page as a draft, lint it on the renderer and take a few stills, without
rendering. Give one of `html` (new page), `draft_id` (alone, or with `edits` or `html`), or
`recipe` with `params`. Replies with the draft_id, its pad file, lint findings, length and stills.

Write the page in the pad, never inline: `pad_write` it (in parts with `append`; repetitive
parts from `run_python` with `pad: true`), then `check_video html="pad:video.html"`. A draft
follows its pad file, the one copy of its page: to fix it, `pad_read` and `pad_edit` that file,
then `check_video draft_id=...` alone. `edits` are saved to the file too. Recipe and `read_video`
pages land in the pad under their own names (the result says which), so you edit the real text.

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
`vendor/d3.min.js`; and `vendor/jb-fx.js` (`JBFX`), pure functions of t for scenes and cuts
(slides, cutTimes, glCut, fadeIn, fadeOut), camera (kenBurns, shake, parallax, focusPull,
letterbox, spin), finish (grade, bloom, chromatic, filmLook, grain, vignette), beat cuts
(zoomPunch, stutter, montage), shaderLook, depthParallax, audio (react, spectrum, oscilloscope,
waveform, meter, onBeats, onBars, pulse), text (kinetic, karaoke, captions, lyrics, titleCard,
endCard, lowerThird, countUp, scramble, typewriter), looks (particles, synthGrid, beams,
noiseWash, glow) and maths (lerp, ease, noise2, fbm, rng). Use JBFX rather than drawing a scope
or bars by hand or redefining lerp, ease or noise. Before your first page in a chat, call
`check_video reference=true` once: it answers every helper's options, the transitions and
looks, and a worked page. An option or name JBFX does not know comes back under `JBFX issues`.

There is no set count of revisions, drafts or stills: take stills again after a change you
need to see, and render once the page looks right. When fixes stop converging, render the
draft as it is or use a recipe, and tell the owner which.
