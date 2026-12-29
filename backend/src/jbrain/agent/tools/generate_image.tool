---
name: generate_image
version: 7
permission: web
side_effecting: true
cost_class: expensive
# NOTE: no JSON-Schema `enum` below (gpt-oss's grammar path segfaults on one; see
# canvas.tool). Allowed values live in the descriptions; the handler validates them.
params:
  type: object
  properties:
    prompt:
      type: string
      description: "What the picture shows, as a vivid scene description: subject, setting, lighting, style, mood, camera/framing (e.g. \"portrait of a weathered starship engineer, oil-stained jumpsuit, warm workshop light, painterly sci-fi illustration, head and shoulders\")."
    resolution:
      type: string
      description: "REQUIRED. tiny (512px, ~2-4 s warm: portraits, avatars, thumbnails, quick scene art), small (768px), medium (1024px, the model's native size: a finished picture), or large (1280px: only when the owner wants detail). Smaller is faster; pick the smallest that serves the use."
    aspect:
      type: string
      description: "square (default), portrait (3:4), landscape (4:3), tall (9:16, phone wallpaper) or wide (16:9, a banner or scene backdrop)."
    model:
      type: string
      description: "standard (default, fast: FLUX.2 klein 4B) or hd (klein 9B: finer detail, faces and prompt following, slower and heavier). Pick hd yourself, unasked, for a scene with four or more characters, a single close-up where a face must read well, or a second try at a picture the standard model got wrong, and for every picture of a set once one of them needs it; otherwise standard, which also suits quick looks and avatars in batches. Model and resolution are separate choices: hd at tiny or small is fine."
    seed:
      type: integer
      description: Reuse a seed from an earlier image to keep its look while changing the prompt (optional; omitted = random).
  required: [prompt, resolution]
examples:
  - {prompt: "a single red poppy in a sunlit meadow, shallow depth of field, soft morning light, photograph", resolution: "medium"}
  - {prompt: "portrait of a grizzled asteroid miner, scar across the cheek, helmet under arm, gritty sci-fi concept art, head and shoulders", resolution: "tiny", aspect: "portrait"}
  - {prompt: "a quiet starport at dusk, cargo haulers on the pad, amber lights, cinematic matte painting, no text", resolution: "small", aspect: "wide"}
---
Paint a picture on the owner's own box with FLUX.2 [klein] (4B, or 9B with `model: hd`) and show it in the chat. It
renders beside the language model in a few seconds once warm (the first one loads the model,
~15-30 s). The owner sees a live preview while it samples, then the image card.

**What it is good at:** scenes, portraits and characters, creatures, landscapes, objects,
textures, moods, art styles (photo, painting, concept art, pixel art, watercolor), and
backgrounds or backdrops for something else.

**What it cannot do — do not ask it to:** charts, graphs, tables, diagrams, maps with real
geography, UI mockups, exact text or numbers (signs, labels, captions, logos come out as
gibberish), precise counts or layouts, or a specific real person's likeness. For anything
that needs exact text, numbers or structure, generate only the picture part (a background,
an illustration, a texture — say "no text" in the prompt) and then lay the precise content
over it on a `canvas` page, referencing this image as `jbrain-image:<image_id>`. A data
chart is a `canvas` page too, drawn in HTML and inline SVG.

**Always pick `resolution`.** tiny for portraits, avatars, tokens and fast scene art (resize
in HTML if you need it smaller; there is nothing below 512), medium for a finished
standalone picture, large only when asked for detail.

Write the prompt as a description, not an instruction ("a lighthouse in a storm at night,
crashing waves, oil painting", not "make me a picture of…"). No negative prompt: say what
you want, and add "no text" when the image must stay clean for an overlay.

If the box is short on memory the tool refuses with the numbers and nothing is unloaded:
tell the owner. A smaller resolution needs no less memory, so don't retry at another size; after hd, the standard model does need less. An hd render you chose yourself that is refused for memory, or a 9B that is not installed, is redone with the standard model at once; say so. The result's `image_id` works for the rest of
the chat with `edit_image`, `view_images` (or `analyze_image` when you can't see pictures)
and `canvas`.
