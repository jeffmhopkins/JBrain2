---
name: desk_share
version: 1
permission: web
cost_class: cheap
params:
  type: object
  properties:
    name:
      type: string
      description: The pad file to share (notes.md), or a desk file's name (desk/notes.md).
    as:
      type: string
      description: "Optional. The name it takes on the desk, without desk/ (default: the file's own)."
  required: [name]
examples:
  - {name: sources.md}
  - {name: draft.md, as: outline.md}
---
Put a copy of one of your pad files on the desk, where every helper this chat runs can read
it, and name it to them as `pad:desk/<name>` in a brief or message. Only the text goes, never
its history, so an earlier draft stays yours. The desk is the crew's: put nothing there you
would not say in a brief, and never the owner's private details. To take something off,
pad_delete it. The desk holds 16 files, 4 MB in all.
