---
name: edit_image
version: 7
permission: web
side_effecting: true
cost_class: expensive
# NOTE: no JSON-Schema `enum` below (see generate_image.tool); the handler validates.
params:
  type: object
  properties:
    prompt:
      type: string
      description: "The change to make, said plainly, plus what to keep; for the next frame of a picture set, describe the whole new frame instead, with the cast line, who stands where, and what to keep (e.g. \"add dark aviator sunglasses to the man, keep his face, hair and the background unchanged\")."
    resolution:
      type: string
      description: "REQUIRED. tiny (~0.26 MP), small (~0.6 MP), medium (~1 MP, usual) or large (~1.6 MP). The result keeps the source's aspect ratio at that pixel count."
    source_image_id:
      type: string
      description: An image from this chat to edit (one you generated or rendered earlier). Give this OR source_attachment_id.
    source_attachment_id:
      type: string
      description: An image the owner attached to this chat to edit. Give this OR source_image_id.
    reference_image_ids:
      type: array
      items:
        type: string
      description: "Up to 2 more images (chat image ids or attachment ids) to draw from: a style to match, an object or outfit to put in, a second character to add (optional)."
    model:
      type: string
      description: "standard (default, fast: FLUX.2 klein 4B) or hd (klein 9B: finer detail, faces and prompt following, slower and heavier). Pick hd yourself, unasked, for a scene with four or more characters, a single close-up where a face must read well, or a second try at a picture the standard model got wrong, and for every picture of a set once one of them needs it; otherwise standard, which also suits quick looks and avatars in batches. Model and resolution are separate choices: hd at tiny or small is fine."
    seed:
      type: integer
      description: Reuse a seed to vary an edit while keeping its look (optional).
  required: [prompt, resolution]
examples:
  - {prompt: "add dark aviator sunglasses to the person, keep everything else the same", resolution: "medium", source_attachment_id: "<the attachment's id>"}
  - {prompt: "make it night: deep blue sky with stars, warm window light, same scene", resolution: "small", source_image_id: "<an earlier image_id>"}
---
Edit an image with FLUX.2 [klein] (4B, or 9B with `model: hd`) on the owner's box and show the result next to the
original. Give EXACTLY ONE source: `source_attachment_id` for a photo the owner attached, or
`source_image_id` for an image from earlier in this chat. Ids appear in the history as
`source_attachment_id=…` / `source_image_id=…`; never guess one.

Good edits: add, remove or swap an object or accessory (sunglasses, a hat, a sword), change
clothing, hair, season, weather, time of day or lighting, restyle (as a watercolor, as pixel
art), change the background, put a character from a reference image into the scene. Say what
must stay the same; it keeps the rest of the image as close as it can.

When the change is to one part of the picture (the bottom shelf, the girl on the left), look at
the source first and name that part in the prompt by what is in it, not by a guess at where it
is. If you still cannot tell which part the owner means (a rotated photo, two candidates), ask
them before you spend an edit on it.

Look at the result before you describe it. The edit does not always do what the prompt says:
say what the picture actually shows, and if the change is missing or landed in the wrong place,
tell the owner rather than describing what you asked for.

It cannot add readable text or numbers, draw charts, or make precise pixel-exact layout
changes. For a label or caption on a picture, generated or attached, put the text over it
on a `canvas` page (`jbrain-image:<id>`, an attached photo by its full id) instead.

If the box is short on memory the tool refuses with the numbers and nothing is unloaded:
tell the owner. A smaller resolution needs no less memory, so don't retry at another size; after hd, the standard model does need less. An hd render you chose yourself that is refused for memory, or a 9B that is not installed, is redone with the standard model at once; say so. The result's `image_id` can be edited again.
