---
name: pad_delete
version: 2
permission: web
params:
  type: object
  properties:
    name:
      type: string
      description: The pad file to delete.
  required: [name]
examples:
  - {name: old-draft.md}
---
Delete a pad file and every kept version of it, for good. The pad holds at most 24 files and
8 MB in all; clear out what you no longer need when it fills. Nothing else can bring a deleted
file back, so read it first if you are unsure.

A name `shared:<pad>` (for example `shared:Trip plans`) works on a shared pad instead of
a file of this chat's; see shared_pads.
