---
name: make_video
version: 13
permission: web
side_effecting: true
cost_class: expensive
# NOTE: no JSON-Schema `enum` below (gpt-oss's grammar path segfaults on one; see
# canvas.tool). Allowed values live in the descriptions; the handler validates them.
params:
  type: object
  properties:
    recipe:
      type: string
      description: "A built-in video, no HTML needed: slideshow (photos, cut to the track), title_card, lyrics, spectrum (the track drawn as bars, a ring or a wave), parallax (photos with depth), chart_story or puppet (a cartoon character speaking the narration, full frame). Give this or draft_id, not both."
    params:
      type: object
      description: "The recipe's options; every recipe takes seconds (5-900). slideshow: order (picture names), transition (crossfade, cut, push, zoom), cut_on (bar, beat, 4bars, even), motion (none, gentle, strong, pan: a slow sideways slide with no zoom), crossfade_s (0.2-8, how long each blend lasts; default about 1 s), captions, title, narration (true/false), fit (cover, contain), beat_pulse. parallax: slideshow's, but no fit. title_card: title (required), subtitle, background (a color or picture name), style (clean, bold, cinematic). lyrics: lines (required; strings, or {text, at} with at in seconds), background (picture names), style (clean, bold, cinematic). spectrum: style (bars, ring, wave), background, color (one, or two to blend: \"purple and cyan\"), title. chart_story: steps (required; each {title, labels, values, unit?, note?}, at most 12 bars), narration (true/false). puppet: puppet (tom, an old tinkerer, scout, a phone-faced robot, or a saved puppet's id from the puppets tool), background (a color or picture name), title; it needs narration lines and speaks them all. slideshow, parallax and chart_story also take presenter, a puppet talking over their narration in a corner: {puppet: tom, scout or a saved puppet's id, corner (bottom_right, bottom_left, top_right, top_left), size (0.15-0.7 of the frame's height; default 0.38)}. A hand-written draft takes one through check_video presenter. Its mouth follows lip-sync cues that only narration spoken since 2026-12-29 carries; for an older one, speak the narration again. Every recipe also takes finish, the look the renderer adds as it encodes: {grade, grain, vignette} as a page's data-finish takes it (check_video). Leave it out for the defaults."
    draft_id:
      type: string
      description: A draft_id check_video or read_video gave in this chat (its first 8+ characters are enough), to render that page as it now stands.
    aspect:
      type: string
      description: "For a recipe: landscape (16:9, the default), portrait (9:16) or square. A draft renders at the size its page declares."
    quality:
      type: string
      description: "standard (the default) or draft: the same page laid out exactly as the full render, painted a third the size each way (640x360 for 1080p), same frames and sound, in about 40% of the time. For the owner to review a long video before its full render; its card offers Render full quality."
    span:
      type: array
      items: {type: number}
      description: "With draft_id: [from_s, to_s], the only seconds your revision changed. At standard quality just that part is rendered and spliced into a copy of the chat's earlier full-quality video of this page; as a draft it renders that part alone as a short clip."
    into_video_id:
      type: string
      description: With span, the earlier full-quality video of this page to splice into (default the newest of this draft's page; needed when two of the chat's videos fit and neither is known to be this page's).
    title:
      type: string
      description: The video's name as the card shows it (default the recipe's title, else "Video").
examples:
  - {recipe: "slideshow"}
  - {recipe: "slideshow", params: {transition: "push", cut_on: "beat", title: "Beach Day"}, title: "Beach Day"}
  - {recipe: "title_card", params: {title: "Summer 2026", style: "cinematic"}, aspect: "portrait"}
  - {recipe: "slideshow", params: {motion: "pan", crossfade_s: 4, cut_on: "4bars"}}
  - {recipe: "slideshow", params: {finish: {grade: "warm", grain: 0.2, vignette: 0.3}}}
  - {draft_id: "6f1c2a9e-0000-4000-8000-000000000001", quality: "draft"}
  - {draft_id: "6f1c2a9e-0000-4000-8000-000000000001", span: [20, 30]}
---
Render a video on the owner's box and show it in the chat as a player card. It uses the
pictures, clips, track and narration `video_assets` gathered in this chat.

For photos and a track, call `video_assets` and then `make_video` with
`recipe="slideshow"`: it runs the track's length (60 s with no track; on its own it stops at
3 minutes, and `seconds` sets up to 15), cuts on the bar when the beat is clear, and shows the pictures in the order given. Don't ask
the owner about settings first; the defaults are chosen for that. For slow music (a ballad,
ambient, jazz) or when the owner asks for slow pans and long fades, keep the recipe and pass
`motion="pan"` (it slides without zooming in and out on each shot), a `crossfade_s` of 3-6,
and `cut_on="4bars"` or `"even"` so the shots are long enough to hold the blend; leave
`beat_pulse` off. A page by hand is not needed for that.

For a page of your own, write it with `check_video` and pass its `draft_id` here, never the
page itself. A 1080p render takes about 1.3 s per second of video, a draft about 40% of
that. A video runs at most 15 minutes. For a video over a minute or so, render `quality="draft"` first so the
owner can watch it and ask for changes; the full render comes from the card's Render full
quality, or make_video again once they approve. The tool returns as soon as it starts: the
card follows the render and becomes the player, and the owner is notified when it is done.
Do other work meanwhile, and check on it with `video_status`.

After a full-quality video is made, a revision that changes only part of the page need not
render it all again: pass `span=[from_s, to_s]` covering every second your edits touched,
and only that part is rendered (widened to the nearest keyframes, a few seconds) and spliced
into a copy of the earlier video, which becomes a new video and card. Give the whole changed
stretch: anything outside the span keeps the earlier video's frames and sound. When nothing
fits (another size or length, a replaced picture or track, a root whose finish or mix
changed), it renders whole and says why. With
`quality="draft"`, the span renders alone as a short clip, to check one section's motion.
