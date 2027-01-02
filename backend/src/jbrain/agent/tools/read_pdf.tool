---
name: read_pdf
version: 1
permission: web
cost_class: standard
params:
  type: object
  properties:
    source_attachment_id:
      type: string
      description: The attached PDF's id.
    first_page:
      type: integer
    last_page:
      type: integer
  required: [source_attachment_id]
---
Read an attached PDF's own text, exactly and at once, by page range. A PDF attached this turn
already shows you as much of its text as fits; when its note says pages are NOT read yet, or the
owner asks about a PDF from earlier in the chat, call this with the page to start from
(`first_page`, counted from 1; `last_page` to stop early, or omit it). One call
returns as many pages as the context has room for and says where it stopped, so call again from
there to read on. Use this, not `ocr`, for any PDF that has text of its own (a book, a report, an
exported document): it is exact and takes no time. Pages with no text of their own (a scan) are
named in the result; `ocr` reads those. It shows the owner nothing.
