---
name: canvas
version: 10
permission: web
cost_class: standard
# NOTE: no JSON-Schema `enum` anywhere below, and an op is ONE FLAT object rather than a
# oneOf union. gpt-oss's harmony tool path (llama.cpp `--jinja`) builds a GBNF grammar over
# the tool union, and an `enum` on a property of a many-optional-property object
# deterministically segfaults the upstream (see analyze_stream.tool). Allowed values live in
# the descriptions and are validated in the handler (drawtools.py / draw/scene.py).
params:
  type: object
  properties:
    canvas_id:
      type: string
      description: The canvas to keep drawing on, from an earlier canvas call this chat. Omit to start a new one.
    width:
      type: integer
      description: New blank canvas width in pixels (default 1024). Ignored when drawing on an image or continuing a canvas.
    height:
      type: integer
      description: New blank canvas height in pixels (default 768). Ignored when drawing on an image or continuing a canvas.
    on_attachment_id:
      type: string
      description: Start a canvas ON TOP of an image the owner attached this chat (its id from the "[attached image ...]" line) — the way to box, circle, or label something in their photo or screenshot.
    on_image_id:
      type: string
      description: Start a canvas on top of an image you made or grabbed earlier this chat (a generate_image / edit_image / grab_frame / fetch_image id) — e.g. a generated picture you label or annotate.
    ops:
      type: array
      description: The marks to lay down, applied in order. Give the WHOLE figure in one call, not one op per call. Each op is a flat object; fields an op doesn't use are ignored.
      items:
        type: object
        properties:
          op:
            type: string
            description: "One of: text | line | arrow | rect | callout | label_box | html | delete | move | clear. text = words at (x,y). line = (x,y) to (x2,y2); arrow = the same with a head at (x2,y2). rect = a box at (x,y) sized w by h. callout = a text bubble at (x,y) with a leader line to (x2,y2) — point at a thing and say what it is. label_box = a box around (x,y,w,h) captioned with `text` — the photo-annotation op. html = render real HTML+CSS inside the box at (x,y,w,h). delete / move act on an earlier op's `id`; clear removes every mark."
          x:
            type: number
            description: Left/start x in pixels, or 0-1000 with units norm1000 (0 = left edge).
          y:
            type: number
            description: "Top/start y in pixels, or 0-1000 with units norm1000 (0 = TOP edge; y grows DOWNWARD)."
          x2:
            type: number
            description: End x — for line / arrow / callout, the point being pointed AT.
          y2:
            type: number
            description: End y — for line / arrow / callout.
          w:
            type: number
            description: Width, for rect / label_box / html.
          h:
            type: number
            description: Height, for rect / label_box / html.
          text:
            type: string
            description: The words, for text / callout / label_box. A label, not a paragraph.
          html:
            type: string
            description: "For op=html: real HTML with inline CSS, rendered by a browser inside the box. Use it for anything the shape ops are clumsy at — wrapped paragraphs, lists, small tables, a styled card. Flexbox, border-radius, box-shadow and rgba all work. It has NO network: no external images, fonts, scripts or stylesheets — inline everything. The one exception is a picture from this chat: write src=\"jbrain-image:<image_id>\" on an <img> (or url(jbrain-image:<image_id>) in CSS) with an id generate_image, edit_image, crop_regions, render_html or fetch_image returned, or the full id of a photo attached to this chat, at most 4 per block. A crop fills its box with style=\"width:100%;height:100%;object-fit:cover\"."
          tone:
            type: string
            description: "One of: auto | danger | warn | info | ok | accent | neutral. Meaning, not color — the app owns the palette. danger is rose, warn amber, info steel blue, ok green, accent violet, neutral near-black; auto (default) is rose over a picture and near-black on a blank sheet. Do NOT send hex."
          size:
            type: number
            description: "Text size in pixels (default 28; 44 for a title, 20 for a small note)."
          width:
            type: number
            description: Stroke thickness in pixels (default 3).
          fill:
            type: boolean
            description: Fill a rect with a translucent tint instead of outlining it (default false, so what is underneath stays visible).
          id:
            type: string
            description: Which earlier mark to act on, for delete / move (the e1, e2... ids this tool returns).
          dx:
            type: number
            description: How far right to shift, for move (negative = left).
          dy:
            type: number
            description: How far down to shift, for move (negative = up).
        required: [op]
    units:
      type: string
      description: "pixels (default) or norm1000. With norm1000, every x, y, x2, y2, w, h, dx and dy in this call runs 0-1000 across the canvas (x and w across its width, y and h down its height, 0,0 top-left) whatever its pixel size, the scale you point in when you see the picture yourself. Text size and stroke width stay pixels."
    look:
      type: string
      description: Optional, and only for a model that cannot see images (one that can gets the canvas itself with every result, so it just looks). A concrete question about the canvas as it stands, e.g. "does the red box contain the water heater?" or "where is the drain valve?". The canvas is rendered and read back by the on-box vision model. When you ask WHERE something is, the answer includes its box already converted into THIS canvas's pixel coordinates — use those numbers directly in your next ops rather than re-estimating them. Use it to AIM before annotating a photo, and once at the end to check. Ask something answerable — never "does this look good?". Three looks per turn.
  required: []
examples:
  - {on_attachment_id: "...", look: "where is the water heater?"}
  - {canvas_id: "cv1a2b3c", ops: [{op: "label_box", x: 610, y: 300, w: 180, h: 170, text: "water heater", tone: "danger"}, {op: "callout", x: 60, y: 620, x2: 700, y2: 470, text: "drain valve leaking here"}]}
  - {width: 1024, height: 640, ops: [{op: "text", x: 40, y: 60, text: "Backup flow", size: 44}, {op: "rect", x: 60, y: 140, w: 240, h: 110}, {op: "text", x: 90, y: 205, text: "Laptop"}, {op: "arrow", x: 310, y: 195, x2: 470, y2: 195}, {op: "rect", x: 480, y: 140, w: 240, h: 110}, {op: "text", x: 515, y: 205, text: "NAS"}]}
  - {canvas_id: "cv1a2b3c", ops: [{op: "html", x: 60, y: 520, w: 460, h: 130, html: "<div style='background:rgba(207,138,143,.92);border-radius:14px;padding:14px 18px;font:600 22px system-ui;color:#fff'>Drain valve — leaking<div style='font-weight:400;font-size:16px;opacity:.9'>wet since Tuesday · check monthly</div></div>"}]}
  - {canvas_id: "cv1a2b3c", ops: [{op: "move", id: "e2", dx: -40}, {op: "delete", id: "e5"}]}
  - {canvas_id: "cv1a2b3c", units: "norm1000", ops: [{op: "html", x: 140, y: 620, w: 200, h: 200, html: "<img src='jbrain-image:<crop image_id>' style='width:100%;height:100%;object-fit:cover'>"}]}
  - {canvas_id: "cv1a2b3c", units: "norm1000", ops: [{op: "label_box", x: 412, y: 230, w: 60, h: 48, text: "1"}, {op: "label_box", x: 555, y: 301, w: 58, h: 50, text: "2"}]}
---
Draw exact marks — text, lines, arrows, boxes, callouts, and real HTML blocks — at pixel
coordinates, on a blank sheet or on top of an image. This is the tool for **"put a red box
around this in the photo"**, **"point at the X and label it"**, **"annotate this
screenshot"**, and **"sketch a quick diagram of A to B to C"**.

Coordinates are pixels from the TOP-LEFT (or 0-1000 with `units: "norm1000"`): x grows right, y grows DOWN. Every call returns
the canvas id, its size, and every mark on it with its id, so you always know the current
state — read that back rather than guessing what is there.

Work in whole figures: put the entire drawing in ONE `ops` array. Marks are kept as a list,
not baked into pixels, so you fix one later by id — `{"op":"delete","id":"e4"}`,
`{"op":"move","id":"e4","dx":-40}` — instead of starting over. If one op is malformed the
rest still apply and you are told which failed and why.

For anything wordy or styled — a wrapped paragraph, a list, a small table, a card with a
heading — use `op: "html"` and write real HTML with inline CSS. It renders in a browser, so
flexbox, rounded corners, shadows and translucency all work. It has no network access, so
inline every style and never reference an external image, font, script or stylesheet. A
picture from this chat is the exception: `<img src="jbrain-image:<image_id>">` places a
`generate_image` / `edit_image` (or `render_html` / `fetch_image`) picture inside the block,
sized and positioned by its CSS, so a blank sheet can hold a generated picture beside text or
two pictures side by side. A `crop_regions` crop works the same way, so a piece cut from one
picture can be pasted onto another: open the canvas on the target picture and add an `html`
block at the spot, its `<img>` the crop's id filling the box (e.g. an X cut from one board
placed in a cell of a blank one). To put marks over ONE picture instead, open the canvas on
it with `on_image_id`.

**If a canvas result says the canvas is attached, you can see it** — no `look` needed, and
no doubt about it. Read each position straight off the picture as 0-1000 fractions of its
width and height (still x, y, w, h — not corners), and draw with `units: "norm1000"`. Never
estimate pixels in the size you think it is displayed at and convert: a 3072x4080 photo
and a 1024x768 sheet are both 0-1000, and a center or a margin on that scale is simple
enough to pick directly. Then check the next result before adding more. When a placement
is uncertain, do not settle it in your thinking: lay down your best guess, look at the result,
and `move` what is off by id. Seeing the canvas is faster and surer than reasoning it out. A picture not
already in view (an older one, or a generated one from an earlier turn) can be opened with
no ops: the result shows it to you.

**If you cannot see images, you cannot see the canvas.** Pass `look` to have the on-box vision model read it back to
you — that is how you find *where* a thing is in the owner's photo before you box it, and how
you check the finished figure. Ask a concrete, checkable question. A "where is X" look comes
back with the box already in this canvas's pixels; trust those numbers over your own estimate
of the photo, because they are measured against the exact frame your ops are drawn on. Draw from what you know
rather than looking after every change; you get three looks and ten calls per turn.

Nothing is shown to the owner until you call **`show_canvas`** — do that once the figure is
right, then say in a sentence what you drew.

**Not for data, not for pictures.** To plot numbers — a trend, a breakdown, a comparison —
use `render_chart` (dates) or `render_bars` (categories); they draw a real interactive graph
and this does not. This cannot make a picture or change what a photo *shows* — it only lays
marks on top (`generate_image` / `edit_image` do that). To read or measure an image rather
than mark it up, use `analyze_image` or `ocr`.
