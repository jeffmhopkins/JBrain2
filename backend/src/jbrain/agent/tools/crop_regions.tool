---
name: crop_regions
version: 6
permission: web
side_effecting: true
cost_class: standard
params:
  type: object
  properties:
    show:
      type: boolean
      description: Default true posts the crops; false returns only their image ids to you.
    source_attachment_id:
      type: string
      description: The image the owner attached this chat to cut regions out of (its id from the "[attached image ...]" line). Give this OR source_image_id.
    source_image_id:
      type: string
      description: An image you made or grabbed earlier this chat (grab_frame / fetch_image id). Give this OR source_attachment_id.
    target:
      type: string
      description: What to cut out, in plain words — "each face", "every product label", "the two dogs". One crop per distinct instance found. Give this OR boxes.
    units:
      type: string
      description: "pixels (default) or norm1000: with norm1000 each box's x and w run 0-1000 across the image's width and y and h 0-1000 down its height, the scale you point in when you see it."
    boxes:
      type: array
      description: Explicit regions, when you already know where they are (you can see the image, or read them off a canvas look). In pixels, or on the 0-1000 scale with units norm1000. Give this OR target.
      items:
        type: object
        properties:
          x:
            type: number
            description: Left edge in pixels.
          y:
            type: number
            description: Top edge in pixels (0 = TOP; y grows downward).
          w:
            type: number
            description: Width in pixels.
          h:
            type: number
            description: Height in pixels.
          label:
            type: string
            description: A short name for this crop, shown under it.
        required: [x, y, w, h]
  required: []
examples:
  - {source_attachment_id: "...", target: "each face"}
  - {source_attachment_id: "...", target: "every product label"}
  - {source_image_id: "...", boxes: [{x: 610, y: 300, w: 180, h: 170, label: "water heater"}]}
---
Cut regions out of ONE image and show the owner each one as its own saveable picture — the
tool for **"export each face as a separate image"**, **"crop out every label"**, **"pull
that one part out of the photo"**.

Give a source (an attachment the owner sent, or an image you made/grabbed) plus EITHER
`target` — what to find, in words — or `boxes` when you already know the pixel regions. The
card (left out with `show: false`) shows the original with each region marked, so the
owner can see where every crop came from. Each crop is a chat image with its own id, so it
can also be pasted elsewhere: a canvas `html` block with `<img src="jbrain-image:<id>">`
places it at any spot on another picture.

**Say how many you found, and do not imply it is all of them.** Finding regions in an image
is unreliable in one specific direction: it MISSES things silently. Six faces returned from a
photo of fourteen people looks exactly like a complete answer. The result tells you the count
that was actually cut — repeat that number to the owner, and if they expected more, say
plainly that some may have been missed rather than asserting the set is complete.

At most 12 crops per call; anything smaller than a thumbnail is skipped as a mis-detection.

To MARK UP an image instead of cutting it apart — a box, an arrow, a label drawn on top —
use `canvas`. To read an image's exact text, use `ocr`; to look closer, `view_images` with
a `region`. This tool does not
alter the original: it only copies regions out of it.
