---
name: canvas
version: 19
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
      description: >-
        A new page's height in CSS pixels. OMIT it for a card, list, table or chart (measured to fit, components stack); give it only to PLACE things at x, y, e.g. text over a picture.
    theme:
      type: string
      description: >-
        A new page's ground: dark (default, flush with the app's card) or light.
    pad:
      type: integer
      description: A new page's inner margin in pixels (default 28 for a measured page, 0 for one with a height; max 120).
    on_attachment_id:
      type: string
      description: >-
        Open the figure ON a photo the owner attached this chat (its id from the "[attached image ...]" line) to mark things in it.
    on_image_id:
      type: string
      description: >-
        Open the figure on an image you made or grabbed this chat, to mark things in it.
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
            description: >-
              For html and set: real HTML with inline CSS (flexbox, grid, tables, gradients, rgba all work); give parts you may change an id="..." for edit. No network: no external images, fonts or stylesheets. Scripts do not run; draw with HTML, CSS and SVG. A picture from this chat goes in as jbrain-image:<id> (<img src="jbrain-image:<id>"> or url(...)) with the FULL image_id a tool returned or the full id of a photo attached to this chat; up to 4 per render.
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
      description: >-
        Post the figure to the owner as a card. Nothing reaches them without it and each show is a new card, so show each figure once, when it is right.
    caption:
      type: string
      description: A short caption for the card when you show it, e.g. "Three plans compared".
    widget:
      type: string
      description: >-
        The name of a widget in this chat this figure is the big view of (a bigger map, a week's chart from its values). When shown, the widget's card opens it.
    look:
      type: string
      description: >-
        Only for a model that cannot see images: a concrete question about the figure ("is any text cut off?", "where is the drain valve?"), answered by the on-box vision model; a where answer comes in this figure's coordinates. Six a turn.
  required: []
examples:
  - {ops: [{op: "html", html: "<h2 style=\"margin:0 0 12px\">Plans</h2><table style=\"width:100%;border-collapse:collapse\"><tr style=\"text-align:left\"><th>Plan</th><th>Cost</th></tr><tr><td>Basic</td><td id=\"basic\">$9</td></tr></table>"}], show: true, caption: "Plans compared"}
  - {width: 1200, height: 900, units: "norm1000", ops: [{op: "html", x: 0, y: 0, w: 1000, h: 1000, html: "<img src=\"jbrain-image:<image_id>\" style=\"width:100%;height:100%;object-fit:cover\">"}, {op: "html", x: 40, y: 60, w: 300, h: 400, html: "<div id=\"stats\" style=\"padding:6%;background:rgba(0,0,0,.55);border-radius:12px;color:#fff;font:600 26px system-ui\">Brown pelican<div id=\"weight\" style=\"font-weight:400\">2–5 kg</div></div>"}]}
  - {canvas_id: "cv1a2b3c", ops: [{op: "move", id: "e2", dx: 500}, {op: "edit", id: "e2", find: "2–5 kg", replace: "2.7–5.5 kg"}]}
  - {canvas_id: "cv1a2b3c", show: true, caption: "Pelican, named"}
  - {on_attachment_id: "...", units: "norm1000", ops: [{op: "label_box", x: 412, y: 230, w: 60, h: 48, text: "1"}, {op: "callout", x: 60, y: 820, x2: 560, y2: 470, text: "drain valve leaking", tone: "danger"}]}
  - {canvas_id: "cv1a2b3c", ops: [{op: "resize", id: "e1", w: 220}, {op: "set", id: "e3", text: "2", tone: "warn"}, {op: "delete", id: "e5"}]}
---
Your one figure tool: draw an answer and show it to the owner as an image card. A figure is
a list of elements with ids, so you fix one by id instead of starting over; every result
lists the ids (and those inside each html component), so read them back, never guess.

**Cards: a page with no height.** A comparison table, step card, spec sheet or summary: open
a page (no `on_...` id), write `html` components, which stack, and pass `show: true` in the
same call. The page is measured to fit. The app already frames the image, so no outer
border, panel, rounded corner, shadow or margin around the page (`pad` is the gutter); style
the content instead. Nothing you write executes (the owner gets pixels), so write the markup
in the call or the pad, not first as a draft in your thinking.

**Long markup goes in the pad first.** A diagram, a big SVG or anything past about 3,000
characters: `pad_write` it (build a big one in parts with `append`), then pass the `html` as
exactly `pad:<name>`. To change it, `pad_edit` the file and send the same name again, so a fix
costs the lines that changed, never the whole figure typed out again. Split a large figure
into components (a header, each box, the connectors as one SVG) so a change touches one.
Inline html this long is moved to the pad for you, and the result names the file.

**Charts are pages too, drawn now.** A bar chart, line chart or ranking of numbers you
already have goes straight into this call: no `run_python` first, because the browser does
the arithmetic. Size each bar `width: calc(12 / 12 * 100%)` (value over the largest), and
draw a series as an inline `<svg preserveAspectRatio="none">` whose viewBox is in the data's
own units, with a `polyline` at x = position, y = minus the value (`viewBox="0 -181 3 8"`,
`points="0,-180 1,-178 2,-175 3,-174"`, `vector-effect="non-scaling-stroke"`), so no number
is converted. Print the plotted numbers
as labels, plot only numbers you have, and say where they came from.

**Text over a picture: a page with a height.** A title, stat panel or caption over a whole
picture (one a tool made, or the owner's by its full id) is a page even when the owner says
"canvas". Make it the picture's shape (1024x768: `width: 1200, height: 900`), place the
picture as an `html` component filling it (`x:0, y:0, w:1000, h:1000` with norm1000, `<img>`
styled `width:100%;height:100%;object-fit:cover`), and each overlay as its own component,
read off the picture in norm1000, with a scrim so it reads anywhere. A component is cut off
at its `h`: give text room and check nothing is clipped.

**Pointing at things in a photo: open the figure on it** with `on_attachment_id` (or
`on_image_id`), then `label_box`, `callout`, `arrow`, `rect` and `text`, in the photo's pixels
or norm1000. Box one object per mark, tight around it. An `html` component can sit on it too.
These shape marks need a model with measured grounding (a result says if yours isn't), and
a page with no height takes only `html`, `set`, `edit`, `delete` and `clear`.

**Draft, look, fix.** Lay down a rough guess, look at the render, and fix by id with `move`,
`resize`, `set` or `edit`. If a result says the figure is attached, you can see it: read
positions off it as 0-1000 fractions with `units: "norm1000"`, never pixels you estimate.
If you cannot see images, pass `look` with a concrete question. Twelve calls and six cards a
turn, two of them per figure.

**Show once, when it is right.** Nothing reaches the owner without `show: true`, and every
show is a new card. A card with no height can show as it is written; if you can see renders,
a placed figure shows on its own call (`canvas_id`, `show: true`, no ops) after you checked
it. Show again only for a real fault you fixed and checked. Never paste a link or read the
figure back; say in a sentence what it shows.

**A widget's big view.** A figure drawn from a widget's values (a bigger map, a week's chart)
names it with `widget`, and once shown, the widget's card opens it. Show it again with the same
`widget` when its values move on; the newest shown is the one the card opens.

**Not for painting**: changing what a photo shows is `generate_image` / `edit_image`;
reading an image is `ocr` or `view_images`.
