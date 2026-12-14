---
name: render_html
version: 5
permission: web
side_effecting: true
cost_class: standard
# NOTE: no JSON-Schema `enum` below. gpt-oss's harmony tool path (llama.cpp `--jinja`)
# builds a GBNF grammar over the tool union and an `enum` on a property of a
# many-optional-property object deterministically segfaults the upstream (see
# analyze_stream.tool / canvas.tool). Allowed values live in the descriptions and are
# validated in the handler (htmltools.py).
params:
  type: object
  properties:
    html:
      type: string
      description: "The markup to render — real HTML with inline CSS, laid out by a browser. Flexbox, grid, tables, border-radius, box-shadow, gradients and rgba all work. It has NO network access: no external images, fonts, scripts or stylesheets, so inline everything (a data: URI is fine). To use an image a tool gave you an image_id for (generate_image, edit_image, crop_regions, fetch_image, an earlier render), or a photo the owner attached to this chat (its full id from the \"[attached image ...]\" line), write jbrain-image:<id> where the URL goes — <img src=\"jbrain-image:<image_id>\"> or background-image:url(jbrain-image:<image_id>) — and it is inlined for you (up to 4 per page)."
    caption:
      type: string
      description: A short caption for the card, e.g. "Three plans compared" (optional).
    width:
      type: integer
      description: Layout width in CSS pixels (default 900, min 240, max 1600). Wider suits a table with many columns; narrower suits a phone-shaped card.
    height:
      type: integer
      description: Fixed height in CSS pixels. OMIT THIS unless you need a specific shape — left out, the page is measured and the image comes back exactly as tall as the content, with no empty space.
    theme:
      type: string
      description: "Page background: dark (the default — light text on the app's own dark surface, so the image sits flush in the card) or light (dark text on white, for a document/print look). Set colors inside your own markup as usual; this is just the ground they sit on."
    pad:
      type: integer
      description: Inner margin around the whole page in pixels (default 28, max 120). Use 0 only for artwork that should run edge to edge.
    look:
      type: string
      description: Optional, and only for a model that cannot see images (one that can gets the render itself with the result, so it just looks). A question about the rendered image, answered by a vision model that looks at it — e.g. "is any text cut off or overlapping?".
  required: [html]
examples:
  - {html: "<h2 style=\"margin:0 0 12px\">Plans</h2><table style=\"width:100%;border-collapse:collapse\"><tr style=\"text-align:left\"><th>Plan</th><th>Cost</th></tr><tr><td>Basic</td><td>$9</td></tr></table>", caption: "Plans compared"}
  - {html: "<img src=\"jbrain-image:<image_id>\" style=\"position:absolute;inset:0;width:100%;height:100%;object-fit:cover\"><div style=\"position:absolute;left:4%;top:6%;width:30%;padding:2%;background:rgba(0,0,0,.55);border-radius:12px;color:#fff;font:600 28px system-ui\">Brown pelican</div>", width: 1200, height: 900, pad: 0, caption: "Pelican, named"}
---
Write a page in HTML + CSS, render it to an image, and show it to the owner as a picture card.
One call does both — render and show — so the owner sees it as soon as this returns.

Reach for it when the shape of the answer matters and prose fights you: a comparison table, a
step-by-step card, a spec sheet, a receipt-style breakdown, a labeled diagram in CSS boxes, a
summary with headings and rules. You are fluent in HTML and the browser does the layout, so this
is the general "show it, don't just say it" tool.

**Do not draw a card around your card.** The app already puts the image in a framed, rounded
panel with a caption underneath. So no outer border, no background panel, no rounded corner and
no drop shadow around the whole page, and no outer margin or padding — `pad` handles the gutter.
A frame inside a frame looks like a bug. Style the CONTENT: headings, table rules, chips, dividers,
color on the parts that carry meaning.

Leave `height` out (an overlay on a picture, below, is the exception). The image is measured to fit what you wrote, so a short card comes back short;
setting a height you guessed leaves a band of empty background that reads as a second frame.

It has **no network**. External images, fonts, scripts and stylesheets are blocked, so inline
everything; use system fonts and CSS for anything visual. Nothing you write executes anywhere —
the owner receives pixels — so the markup is yours to write freely.

**Pictures in the page.** Any image_id a tool returned this chat (generate_image, edit_image,
crop_regions, fetch_image, an earlier render), and any photo the owner attached to this chat (its
full id from the "[attached image ...]" line), can go in the page: write `jbrain-image:<image_id>` where the URL
goes, as `<img src="jbrain-image:<image_id>">` or `background-image:url(jbrain-image:<image_id>)`.
It is swapped for the picture before the browser sees it; up to 4 per page. This is how to put
exact words over generated art: generate_image paints a background with no text in it, then this
page lays the title, names, numbers or stat block over it in real HTML, which is always crisp and
spelled right. Give overlaid text a scrim (a semi-transparent panel or a text-shadow) so it reads
on any part of the picture, and set `pad: 0` when the picture should run edge to edge.

**Text over a picture is this tool**, whether the picture is one a tool made or a photo the
owner attached, and whether the owner calls it a card, an overlay or a canvas: a title, a stat
panel or a caption laid over the whole image. `canvas` is for pointing at things inside a
picture (boxes, arrows, callouts, numbered marks). To overlay,
make the page the picture's own shape — this is the one time to set `height`, because a page of
absolutely placed layers has no height of its own to measure (a 1024x768 picture: `width:
1200, height: 900, pad: 0`) — place the picture with
`position:absolute;inset:0;width:100%;height:100%;object-fit:cover`, and place every overlay
in percent (`left:4%;top:6%;width:30%`) read straight off the picture as fractions of its
width and height. Never estimate pixels and convert between the picture's size, the size you
see it at and the page's size: percent is the same number in all three.

**Draft, look, then fix.** Do not settle where things go in your thinking: write a first
version with your best guess at the layout (rough is fine), look at the render that comes back
(or pass `look` if you cannot see images), and fix what is off with a second call. Seeing the
page is faster and surer than working it out in your head. Write the markup in the call, not
first as a draft in your thinking.

Not for data plots: a bar or line chart belongs in `render_bars` / `render_chart`, which draw a
real interactive chart the owner can read values off. Not for painting photographs or artwork either (that is `generate_image`), and
not for boxing, circling or pointing at things in an image the owner sent you — if `canvas` is in
your tool list, that is the tool for that job.

The card the owner sees carries the whole render, so do NOT read it back in prose — say in one
sentence what it shows, and never paste a link or claim to be attaching a file. **If the result
says the render is attached, you can see it**: check it yourself, once, and fix what is wrong with
another call; leave `look` out. If you cannot see images and are not sure the layout worked, pass
`look` and a vision model will tell you what the image actually looks like. The returned `image_id` stays readable for the rest of the chat — if `analyze_image` is in your
tool list, you can pass that id to it later to look at the render again.
