---
name: save_report
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    question:
      type: string
      description: The research question the report answers, in the owner's terms.
    markdown:
      type: string
      description: >-
        The whole report in Markdown. Put a [^n] marker after each claim, where n is the
        claim's source's position in `sources` (1 for the first).
    sources:
      type: array
      items:
        type: string
      description: >-
        The URLs the report cites, in [^n] order. Each must be a page you opened and read in
        this conversation yourself (web_fetch, the page browse ended on, a video transcript),
        not a search result and not a page only a sub-agent read.
    retention_days:
      type: integer
      description: Optional. Delete the report after this many days, for time-bound topics like news.
  required: [question, markdown, sources]
examples:
  - question: Which 35-45 L carry-on backpacks are worth buying?
    markdown: "## Picks\n\nThe Allpa 35L is the most-recommended all-rounder.[^1] ..."
    sources: ["https://www.example.com/best-carry-on-backpacks"]
---
File a finished research report in the owner's research library and show it as a report
card. Use it for the last task of a research plan, once the findings are in the plan's notes.
Every [^n] must name a source in the list, every source must be cited, and every source must
be a page a tool actually read here. Don't write links into the report body: cite with [^n]. If one isn't, nothing is saved and the reply names the
problem; fix the report and call again. Saving the same question again replaces the older
report.
