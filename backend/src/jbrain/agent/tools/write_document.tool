---
name: write_document
version: 1
permission: web
# It posts a card, so it counts as mutating for the loop's Reflexion trigger, as canvas does.
side_effecting: true
params:
  type: object
  properties:
    title:
      type: string
      description: The document's title, short and specific ("Lisbon packing list"). It names the download too.
    markdown:
      type: string
      description: >-
        The whole document in Markdown: headings, lists, tables, code blocks. Images are not
        shown.
  required: [title, markdown]
examples:
  - title: Lisbon packing list
    markdown: "# Lisbon packing list\n\n## Clothes\n\n- 4 shirts\n- light rain jacket\n"
---
Make a Markdown document the owner can keep: it shows as a document card in the chat and
collects in the chat's Artifacts, where they can copy, share or download it as a .md file.
Use it when the owner asks for a document, a file, a write-up, a list or a draft they will
keep, send or reuse (a letter, a checklist, notes, a how-to, a template), not for an ordinary
answer. Write the whole document in one call. To change one, call again with the same title
and the whole revised text; the newer version replaces the older in Artifacts. A cited
research report is save_report's job, not this.
