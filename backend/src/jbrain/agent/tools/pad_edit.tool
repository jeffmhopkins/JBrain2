---
name: pad_edit
version: 2
permission: web
params:
  type: object
  properties:
    name:
      type: string
      description: The pad file to change.
    edits:
      type: array
      description: "Changes applied in order: each {find, replace}. Every find must occur exactly once in the file as it then stands."
      items:
        type: object
        properties:
          find: {type: string}
          replace: {type: string}
        required: [find, replace]
  required: [name, edits]
examples:
  - {name: video.html, edits: [{find: "font-size: 40px", replace: "font-size: 64px"}]}
---
Change a pad file in place by find-and-replace, the way to fix one part of a long file without
writing the rest again. Copy each `find` from the file as it is (pad_read it first), with
enough nearby text that it matches exactly once. If any find is missing or matches more than
once, nothing changes and you are told which, so a fix never lands half-done. To delete text,
replace it with "". The result says which lines changed.

A name `shared:<pad>` (for example `shared:Trip plans`) works on a shared pad instead of
a file of this chat's; see shared_pads.
