---
name: canvas
version: 14
permission: web
cost_class: standard
# A call with `show: true` posts a card, so every canvas call counts as mutating for the
# loop's Reflexion trigger (loop.py). Accepted (FIGURE_TOOL_PLAN F2): render_html and
# show_canvas, which this tool replaced, were both side-effecting too.
side_effecting: true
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
      description: The figure to keep working on, from an earlier canvas call this chat. Omit to start a new one.
    width:
      type: integer
      description: A new page's width in CSS pixels (default 900, min 240, max 1600). Wider suits a table with many columns; narrower a phone-shaped card.
    height:
      type: integer
      description: A new page's height in CSS pixels. OMIT IT for a card, list or table — the page is then measured to fit and components stack top to bottom. Give it only to PLACE things at x, y — e.g. text over a picture, with the page the picture's shape.
    theme:
      type: string
      description: "A new page's ground: dark (default — light text on the app's own dark surface, so the image sits flush in the card) or light (dark text on white)."
    pad:
      type: integer
      description: A new page's inner margin in pixels (default 28 for a measured page, 0 for one with a height; max 120).
    on_attachment_id:
      type: string
      description: Open the figure ON a photo the owner attached this chat (its id from the "[attached image ...]" line), to box, circle, number or point at things in it.
    on_image_id:
      type: string
      description: Open the figure on an image you made or grabbed this chat (generate_image / edit_image / grab_frame / fetch_image) to point at things in it.
    ops:
      type: array
      description: What to add or change, applied in order. Each op is a flat object; fields an op doesn't use are ignored.
      items:
        type: object
        properties:
          op:
            type: string
            description: "One of: html | text | line | arrow | rect | callout | label_box | set | resize | edit | move | delete | clear. html = a component of real HTML+CSS (at x,y,w,h, except on a page with no height, where components stack). text = words at (x,y). line = (x,y) to (x2,y2); arrow = the same with a head at (x2,y2). rect = a box at (x,y) sized w by h. callout = a label at (x,y) with a leader line to (x2,y2). label_box = a box around (x,y,w,h) captioned with `text`. set = replace an element's html, text, tone, size or fill. resize = new w/h for a box or component. edit = replace exact text `find` with `replace` inside one component's html. move / delete act on `id`; clear removes everything."
          id:
            type: string
            description: The element to act on, for set / resize / edit / move / delete (the e1, e2... ids every result lists).
          x:
            type: number
            description: Left/start x in pixels, or 0-1000 with units norm1000.
          y:
            type: number
            description: "Top/start y in pixels, or 0-1000 with units norm1000 (0 = TOP edge; y grows DOWNWARD)."
          x2:
            type: number
            description: End x, for line / arrow / callout (the point pointed AT).
          y2:
            type: number
            description: End y, for line / arrow / callout.
          w:
            type: number
            description: Width, for rect / label_box / html / resize.
          h:
            type: number
            description: Height, for rect / label_box / html / resize.
          html:
            type: string
            description: "For html and set: real HTML with inline CSS, laid out by a browser. Flexbox, grid, tables, border-radius, box-shadow, gradients and rgba all work. Give parts you may change later an id=\"...\" — results list them, for edit. NO network: no external images, fonts, scripts or stylesheets. A picture from this chat goes in as jbrain-image:<id> where the URL goes (<img src=\"jbrain-image:<id>\"> or url(jbrain-image:<id>)), with a full image_id a tool returned or the full id of a photo attached to this chat; up to 4 per render."
          find:
            type: string
            description: For edit — text copied exactly from the component's html, matching exactly once (e.g. "left:4%" or "<td id=\"w\">3 kg</td>").
          replace:
            type: string
            description: For edit — what replaces `find`.
          text:
            type: string
            description: The words, for text / callout / label_box / set. A label, not a paragraph.
          tone:
            type: string
            description: "One of: auto | danger | warn | info | ok | accent | neutral. Meaning, not color — danger is rose, warn amber, info steel blue, ok green, accent violet; auto (default) is rose over a photo and the page's ink on a page. Do NOT send hex."
          size:
            type: number
            description: "Text size in pixels (default 28; 44 for a title, 20 for a small note)."
          width:
            type: number
            description: Stroke thickness in pixels (default 3).
          fill:
            type: boolean
            description: Fill a rect or label_box with a translucent tint instead of outlining it.
          dx:
            type: number
            description: How far right to shift, for move (negative = left).
          dy:
            type: number
            description: How far down to shift, for move (negative = up).
        required: [op]
    units:
      type: string
      description: "pixels (default) or norm1000. With norm1000, every x, y, x2, y2, w, h, dx and dy in this call runs 0-1000 across the area you place in (x and w across, y and h down, 0,0 top-left) whatever its pixel size. Text size and stroke stay pixels."
    show:
      type: boolean
      description: Post the figure to the owner as a card. Nothing reaches the owner without it, and every show is a new card in the chat, so show each figure ONCE, when it is right. A card with no height can show in the call that writes it. If you can see the render, a placed figure (a height, or a photo) shows on its own call with no ops, after you have checked it; a show sent with changes is held back until you have.
    caption:
      type: string
      description: A short caption for the card when you show it, e.g. "Three plans compared".
    look:
      type: string
      description: Only for a model that cannot see images (one that can gets the figure back with every result). A concrete question about the figure as it stands, read back by the on-box vision model, e.g. "is any text cut off?" or "where is the drain valve?". A WHERE answer comes with its box already in this figure's coordinates — use those numbers. Six looks per turn.
  required: []
examples:
  - {ops: [{op: "html", html: "<h2 style=\"margin:0 0 12px\">Plans</h2><table style=\"width:100%;border-collapse:collapse\"><tr style=\"text-align:left\"><th>Plan</th><th>Cost</th></tr><tr><td>Basic</td><td id=\"basic\">$9</td></tr></table>"}], show: true, caption: "Plans compared"}
  - {width: 1200, height: 900, units: "norm1000", ops: [{op: "html", x: 0, y: 0, w: 1000, h: 1000, html: "<img src=\"jbrain-image:<image_id>\" style=\"width:100%;height:100%;object-fit:cover\">"}, {op: "html", x: 40, y: 60, w: 300, h: 400, html: "<div id=\"stats\" style=\"padding:6%;background:rgba(0,0,0,.55);border-radius:12px;color:#fff;font:600 26px system-ui\">Brown pelican<div id=\"weight\" style=\"font-weight:400\">2–5 kg</div></div>"}]}
  - {canvas_id: "cv1a2b3c", ops: [{op: "move", id: "e2", dx: 500}, {op: "edit", id: "e2", find: "2–5 kg", replace: "2.7–5.5 kg"}]}
  - {canvas_id: "cv1a2b3c", show: true, caption: "Pelican, named"}
  - {on_attachment_id: "...", units: "norm1000", ops: [{op: "label_box", x: 412, y: 230, w: 60, h: 48, text: "1"}, {op: "callout", x: 60, y: 820, x2: 560, y2: 470, text: "drain valve leaking", tone: "danger"}]}
  - {canvas_id: "cv1a2b3c", ops: [{op: "resize", id: "e1", w: 220}, {op: "set", id: "e3", text: "2", tone: "warn"}, {op: "delete", id: "e5"}]}
---
Your one figure tool: make a picture of an answer and show it to the owner as an image card.
A figure is a list of elements, each with an id, so you fix one later by id instead of
starting over. Every result lists the elements and their ids (and the ids inside each html
component), so read that back rather than guessing what is there.

**Cards: a page with no height.** A comparison table, a step card, a spec sheet, a summary
with headings — the shapes prose is bad at. Open a page (no `on_...` id), write the content
as `html` components, which stack top to bottom, and pass `show: true` in the same call. One
call, one card. The page is measured, so a short card comes back short.

Do not draw a card around your card: the app already frames the image in a rounded panel
with the caption under it. No outer border, background panel, rounded corner, shadow or
margin around the whole page — `pad` is the gutter. Style the content: headings, table
rules, chips, colour on what carries meaning. Nothing you write executes anywhere — the
owner receives pixels — so write the markup freely, and write it in the call, not first as
a draft in your thinking.

**Text over a picture: a page with a height.** A title, a stat panel or a caption laid over
a whole picture — one a tool made, or a photo the owner attached by its full id — is a page
even when the owner says "canvas". Make the page the picture's shape and set `height` (a
1024x768 picture: `width: 1200, height: 900`), place the picture as an `html` component
filling it (`x:0, y:0, w:1000, h:1000` with norm1000, its `<img>` styled
`width:100%;height:100%;object-fit:cover`), and place each overlay as its own component,
read straight off the picture in norm1000. Give overlaid text a scrim (a translucent panel
or text-shadow) so it reads on any part of the picture. A component is cut off at its
`h`, so give a text panel room and check that nothing is clipped. To nudge one later:
`move` it, `resize` it (by its `id`, with `w` and/or `h`), or `edit` a style or a value
in it.

**Pointing at things in a photo: open the figure on it.** Boxing, circling, numbering,
pointing at and labeling things inside the owner's photo or screenshot is `on_attachment_id`
(or `on_image_id` for one you made), with `label_box`, `callout`, `arrow`, `rect` and `text`.
The photo stays the owner's own size and coordinates are its pixels, or norm1000. An `html`
component can sit on it too, e.g. a `crop_regions` crop pasted into a spot.

**Draft, look, then fix.** Do not settle placement in your thinking. Lay down your best
guess (rough is fine), look at what comes back, and fix what is off with `move`, `resize`,
`set` or `edit` by id. If a result says the figure is attached, you can see it: read
positions straight off it as 0-1000 fractions of its width and height and use
`units: "norm1000"` — never estimate pixels in the size you think it is shown at and
convert. Box one object per mark, tight around what you see. If you cannot see images, pass
`look` with a concrete question; a "where is X" answer comes back in this figure's
coordinates. You get twelve calls and six cards per turn.

**Showing: once, when it is right.** Nothing reaches the owner until a call passes
`show: true`, and every show is another card in the chat, so drafts stay private: draft,
check the render, fix, check again, and only then show. If you can see the render, a placed
figure shows on a call of its own — `canvas_id` and `show: true`, no ops — so what you show
is what you last saw. Show
a figure again only for a real fault you have since fixed and checked. The app renders the
card itself; never paste a link or read the figure back in prose — say in a sentence what
it shows.

**Charts are pages.** A bar chart, line chart or ranking is a page you draw: CSS bars
(`div`s sized by percent) for categories, inline `<svg>` with a `polyline` for a value over
time, and the numbers you plot printed as labels so the figure stands on its own. Plot only
numbers you already have, and say in your reply where they came from.

**Not for painting.** This cannot paint a picture or change
what a photo *shows* (`generate_image` / `edit_image` do that); to read an image, use
`ocr` (or look at it yourself, zooming with `view_images`).
