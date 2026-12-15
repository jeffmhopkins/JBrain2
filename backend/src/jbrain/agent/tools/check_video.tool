---
name: check_video
version: 3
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
      description: A whole new video page (HyperFrames, at most 2 MB). It becomes a new draft.
    draft_id:
      type: string
      description: A draft from this chat, to revise with `edits`.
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
  - {draft_id: "6f1c2a9e-0000-4000-8000-000000000001", edits: [{find: "font-size: 40px", replace: "font-size: 64px"}]}
  - {recipe: "slideshow", params: {transition: "cut"}}
---
Store a video page as a draft, lint it on the renderer, and take a few still pictures of it,
without rendering. Give exactly one of `html` (a new page), `draft_id` with `edits` (a fix,
never the page again), or `recipe` with `params`. It answers with the draft_id, the lint
findings, the page's length and the stills (shown to you as pictures when you can see them).

Page rules: the root is `<div id="root" data-composition-id="main" data-start="0"
data-duration="S" data-width="W" data-height="H">`; timed elements have `class="clip"` with
data-start and data-duration; `<script src="vendor/gsap.min.js"></script>` in the head and
one paused GSAP timeline registered as `window.__timelines.main` (or CSS animations). No
timers, no Math.random, no network, no http links. Fonts by installed name ("Noto Sans",
"DejaVu Sans", "DejaVu Serif"; "Noto Serif" fails the lint). Assets only as `assets/<name>`
from video_assets.

Numbers come from a tool, not your thinking. Before you write the page or a revision, make one
`run_python` call for every number it needs (positions, sizes, path points, timings, easing keyframes) and
copy its output in. Never estimate a text's width: lay text out with CSS (flexbox, centering,
`text-align`) so no width is needed, and let the stills show whether it fits.

The loop is bounded: a draft takes 3 revisions (two lint fixes and one after the stills), and
a chat starts at most 6 drafts and takes at most 3 rounds of stills an hour. Past either,
render an existing draft with make_video as it is, or use the recipe it names, and tell the
owner which.
