---
name: make_pdf
version: 1
permission: web
cost_class: standard
# It keeps a file in the chat and posts a card, so it counts as mutating, as save_file does.
side_effecting: true
params:
  type: object
  properties:
    title:
      type: string
      description: >-
        The PDF's title, printed at the top and naming the file ("Lisbon packing list").
        Optional with `report`, which uses the report's question.
    report:
      type: string
      description: >-
        A research report in the library to print with its numbered sources: the id a report
        tool returned (save_report's "id …"), or the report's exact question. Nothing is
        retyped, so this is the way to turn a finished report into a PDF.
    markdown:
      type: string
      description: >-
        A document in Markdown (headings, lists, tables, code, [^n] citations), inline or as
        "pad:<file>". Laid out on a clean printed page.
    html:
      type: string
      description: >-
        A page you lay out yourself, for when the layout is the point (a flyer, a form, a
        one-page résumé): HTML and CSS, printed on white paper. Scripts never run and nothing
        is fetched; place a chat picture with src="jbrain-image:<id>". An @page rule sets
        your own margins.
    paper:
      type: string
      description: The sheet size, letter (default), a4 or legal.
    landscape:
      type: boolean
      description: Print sideways (default false).
    show:
      type: boolean
      description: >-
        Whether the owner sees the PDF as a card in the chat (default true). Pass false to keep
        it in Artifacts only.
examples:
  - report: 3f2b8c1e-7a4d-4e8f-9b1a-2c5d6e7f8a90
  - title: Lisbon packing list
    markdown: "## Clothes\n\n- 4 shirts\n- light rain jacket\n"
  - title: Garage sale flyer
    html: "<style>@page{margin:0.5in} h1{font-size:60pt;text-align:center}</style><h1>Garage sale</h1>"
---
Make a PDF the owner can keep, print, share or send. It is kept in this chat's Artifacts,
where it opens in the app's PDF viewer, and shows as a card with its first page. Give exactly
one source: `report` for a research report already in the library (the fastest and most
faithful way, it prints the stored report and its sources), `markdown` for a document, or
`html` for a page whose layout you design. Use it when the owner asks for a PDF, or for
something to print, mail or attach, not for an ordinary answer. Each call makes a new file.
