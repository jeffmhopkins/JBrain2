# Task attachments and the task pad

> **Status:** Proposed · **Last verified:** 2026-12-22

The mocks for `docs/proposed/TASK_ATTACHMENTS_PLAN.md`. `gen.py` builds `mock.html` over the
real tokens (`tokens.css`, copied from `../future-tasks/`, which lifted them from
`frontend/src/styles/tokens.css`), with that mock's chrome copied so the two read as one app.
`render.js` screenshots each phone at 390x844, 2x (`node docs/mocks/task-attachments/render.js`).
Every detail is made up.

## Screens

- `a-edit-task.png`, `a-edit-task-light.png`: **Edit task.** Two new summary rows after *Tools*:
  *Attachments* (*4 · 1 read at start*) and *Task pad* (*On · edited Dec 20*).
- `b-attachments.png`: **the Attachments sheet.** Each file with its kind and size, the owner's
  note to Jerv, and *Read at start* or *When it needs it*. *Upload a file* and *From Artifacts*.
  4 of 10.
- `c-picker.png`: **Add from Artifacts.** Opens on *This task's runs*, grouped by run, beside
  *Kept* and *All chats*. Picked tiles are copied when added.
- `d-attachment.png`: **one attachment.** Name, note for Jerv, when Jerv reads it, where the copy
  came from, *Remove · Replace… · Save*.
- `e-task-pad.png`: **the Task pad sheet.** The switch (off by default), the pad's text, version
  and size, *History* and *View pad*.
- `f-run-chat.png`: **a run's chat.** *Brought from the task* under the task-run marker, then
  Jerv's steps showing what it opened.
- `g-run-shelf.png`: **a run's Artifacts.** What the run made, then *From the task*, read only.
