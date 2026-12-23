---
name: pad_write
version: 4
permission: web
params:
  type: object
  properties:
    name:
      type: string
      description: "A plain file name: letters, digits, dots, dashes, underscores (video.html, notes.md, shots.py)."
    content:
      type: string
      description: The text. It replaces the whole file, or with append goes on the end.
    append:
      type: boolean
      description: true adds content to the end of the file (making it if needed) instead of replacing it.
  required: [name, content]
examples:
  - {name: notes.md, content: "# Shot list\n\n1. Dawn over the harbour\n"}
  - {name: notes.md, content: "2. Gulls on the pier\n", append: true}
---
Write a file in this chat's pad, which keeps it across turns and plan steps. Put any long
piece of work here (a video page, a document, a long reply draft, a script) and build it up
in parts with `append` rather than in one huge call. Change it afterwards with pad_edit, never
by writing it out again. Then hand it to a tool that builds from it by giving that argument as
exactly `pad:<name>` (a search, a fetch or anything that sends its arguments off the box refuses
one): `check_video html="pad:video.html"`, `write_document markdown="pad:letter.md"`,
`run_python code="pad:make_shots.py"`. The tool gets the file's text. A pad holds 24 files of
up to 1 MB each.

Anything over about 3,000 characters belongs here before it goes to a tool. A tool that takes
`pad:` and is sent text that long inline moves it here itself, as a file named for the tool and
argument (`canvas-ops-0-html-3f9a1c.html`), and says so in its result; from then on change that file.

A name `shared:<pad>` (for example `shared:Trip plans`) works on a shared pad instead of
a file of this chat's; see shared_pads.
