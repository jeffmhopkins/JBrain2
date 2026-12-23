---
name: pad_read
version: 3
permission: web
params:
  type: object
  properties:
    name:
      type: string
      description: The file to read. Omit to list the pad's files.
    start:
      type: integer
      description: The first line to show (default 1).
    lines:
      type: integer
      description: How many lines to show (default 200, at most 400).
    find:
      type: string
      description: Show only the lines that contain this exact text, with their line numbers.
    history:
      type: boolean
      description: true lists the file's kept versions (the last 20 saves), newest first.
    version:
      type: integer
      description: Read this earlier version instead of the file as it stands.
    diff:
      type: integer
      description: Show what changed from this version to the file as it stands (or to `version`), as a unified diff.
examples:
  - {}
  - {name: video.html, start: 120, lines: 60}
  - {name: video.html, find: "data-duration"}
  - {name: video.html, history: true}
  - {name: video.html, diff: 3}
---
Read this chat's pad: named text files you keep and change in place (pages, documents,
scripts, notes). With no name it lists the files. With a name it shows a range of lines,
numbered (the numbers and bars are not in the file); with `find` it shows just the lines that
contain that text. Read the lines you are about to change before you pad_edit them, rather
than recalling them: an edit only lands on text that is really there.

Every save keeps a numbered version (the last 20). `history` lists them, `version` reads one,
and `diff` shows what changed since one. To undo, restore a version: `pad_write
content="pad:video.html@3"` (a tool that builds from your work takes `pad:<name>@<n>` for that version's text).

A name `shared:<pad>` (for example `shared:Trip plans`) works on a shared pad instead of
a file of this chat's; see shared_pads.
