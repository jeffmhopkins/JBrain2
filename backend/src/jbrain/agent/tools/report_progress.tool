---
name: report_progress
version: 1
permission: read
cost_class: cheap
params:
  type: object
  properties:
    note:
      type: string
      description: The finding, a sentence or two, with its source.
  required: [note]
examples:
  - {note: "Bolt's 9.58 (Berlin 2009) is still the record per worldathletics.org; checking 2026 news."}
---
Post an interim finding jerv can use before you finish, and share it on the crew board the
other helpers read. Use it once you have something solid that is worth having early; keep
working afterwards. It does not replace your final summary.
