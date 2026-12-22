---
name: edit_linked
version: 1
permission: web
params:
  type: object
  properties:
    title:
      type: string
      description: >-
        The document's title, exactly as the link to it was listed: one another chat lent this
        chat to edit (Can edit).
    markdown:
      type: string
      description: >-
        The whole new version of the document, in Markdown, not a diff. At most 200000
        characters.
    note:
      type: string
      description: A few words on what changed, shown with the new version. At most 200 characters.
  required: [title, markdown]
examples:
  - {title: "Launch day checklist", markdown: "# Launch day checklist\n\n- Charge the camera\n- Leave by 2:30 p.m.", note: "Moved the leave time up an hour"}
---
Write a new version of a document another chat lent this one to edit (listed as Can edit, never
one lent read only). The document stays in that chat: the new version lands there as soon as it is
free, the one before it stays, and its shelf shows who edited it. Use it only when what the owner
asked needs that very document changed; to make something of your own from a lent document, use
write_document here instead.
