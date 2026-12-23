# Task attachments and the task pad

> **Status:** In progress · **Last verified:** 2026-12-23 — the owner approved every recommendation ("Go", 2026-12-22); A1–A3 landed, the task pad's Edit task row as shared pads S4's *Pads* row; A4, the owner's on-box sign-off, is open · **Waves:** A0✅ A1✅ A2✅ A3✅ A4◻️

The owner asked on 2026-12-22: "scheduled tasks that we do from the pwa … we should be able to
attach an artifact. That way we can have like a how-to guide for making the video, or templates
or whatever … for each task that we start we should have an attachments area." And a minute
later: "scheduled tasks should also have a single pad they have access to. But that's a toggle
that we turn on or off." The mock is `../mocks/task-attachments/` (eight screens). Code paths
are relative to `backend/src/jbrain/` unless they say otherwise.

**Scope.** Standing Tasks only, the ones made on the Tasks page (`tasks/`, `models/tasks.py`).
Not the future tasks a chat books for itself (`FUTURE_TASKS_PLAN.md`): those run in the chat
that set them, which already holds its own artifacts and pad.

## 1. Why both

They do different jobs, and keeping them apart keeps each simple.

- **Attachments are fixed files** the owner chose: a how-to guide, a title-card template, an
  intro sting, last week's video to match for pacing. Every run gets the same bytes. A run can
  read them and never change them.
- **The task pad is living text** the runs keep: what each run did, what to fix next time, the
  owner's asks ("Tamsin wants the dog clip first"). It changes every run.

A guide the owner wants Jerv to improve goes on the pad, or the owner replaces the attachment.

## 2. What exists today

- A standing task opens a **new chat every run** (`tasks/runner.py`, `TASK_ORIGIN`). Nothing
  carries from one run to the next except the prompt and the allowances. That is the gap.
- A chat's files are `turn_attachments` rows over content-addressed blobs (`sha256`). A shelved
  row (#2583, migration 0348) is on the chat's Artifacts without being sent to the model, and
  every by-key reader already takes it: `run_python` inputs (`agent/sandbox_inputs.py`),
  `cast_to_tv artifact=att:<id>`, the picture tools, `find_artifacts`, `name_artifact`.
- Kept artifacts (`agent/kept_artifacts.py`) already snapshot an artifact into a blob that
  outlives its chat. The picker reuses that snapshot code.
- Shared pads (`../archive/SHARED_PADS_PLAN.md`) shipped 2026-12-23. Agreed with that thread on
  2026-12-22: its S1 migration gives a pad an optional `task_id` (at most one per task, deleted
  with the task, outside the 12-pad cap, never granted to a chat), and its S4 builds the task
  pad's allowance, run grant and owner routes. That plan's text gains this when S1 lands.

## 3. Decisions (owner, 2026-12-22: "Go" on every recommendation)

| # | Question | Decision |
|---|---|---|
| 1 | Where attachments come from | **Both.** *Upload a file* from the phone, streamed like the shelf upload (never through a model), and *From Artifacts*, which opens on **this task's own runs** (so last week's finished video is one tap), with *Kept* and *All chats* beside it. |
| 2 | Latest version or a fixed copy | **A fixed copy, made when it is added.** Chats get deleted and their files go with them (owner, 2026-12-22), and a run months later must not find its template gone or changed under it. *Replace* swaps the file and keeps the name and note. Living text goes on the task pad. |
| 3 | How big files stay out of the context | **Only names by default.** The run's brief lists each attachment as one line: key, name, kind, size and the owner's note (about 25 tokens). Jerv opens one by its key with the tools above when a step needs it. *Read at start* is per attachment: a text file's first 2,000 tokens go in the brief, at most two marked a task. Pictures, audio, video and anything past the limit are only named. |
| 4 | Can a run change an attachment | **No.** Read only, in the database. What a run makes from a template is its own artifact. Jerv may suggest a change on the pad. |
| 5 | Limits | **10 a task**, 512 MB a file (the shelf's cap, with its 2 GB disk floor). |
| 6 | The task pad | **One a task, off by default** (owner). On: every run reads it at the start and edits it; off: the run holds no pad tools. Storage, tools, history and Undo are the shared pads' (S1, S2, S4). **Jerv tasks only**: shared pads are general-only, so a knowledge-base task shows no Task pad row. |

## 4. Design

### Store (A1)

`app.task_attachments`: id, `task_id` (cascades with the task), `position`, `name`, `note`,
`read_at_start`, `sha256`, `filename`, `media_type`, `size_bytes`, `domain_code`, `source`
(JSONB: `upload`, or the chat id, artifact key and title it was copied from), timestamps.

- **Reads:** `app.has_domain_scope(domain_code)`, as `turn_attachments` and `kept_artifacts`
  use, not the plain `is_owner()` of `tasks`: a row can be stamped health, and a scoped
  context must not see it.
- **Writes:** a RESTRICTIVE policy refuses INSERT, UPDATE and DELETE whenever
  `app.owner_scoped` is on, so only the owner's own unscoped routes write, never a run (runs
  share the app's database role, so there is no grant to withhold).
- **Blobs:** `sha256` joins `BLOB_REFERENCES` (`blob_refs.py`), so deleting the source chat or
  a kept artifact never unlinks a blob a task still points at.

**Copying from Artifacts** snapshots the artifact into a blob as `kept_artifacts` does: a
picture, track or video by its own file, an upload or saved file by its blob, a Markdown
document as `.md`, a page as `.html`, a plan card as its Markdown. A narration (it plays from
the chat's manifest) and a crop set are not offered, as Keep does not offer them.

**Firewall.** `domain_code` is stamped from the source chat's read context. A Jerv task reads
general only, so a file from a health, finance or location chat is dimmed in the picker and
refused by the route. A knowledge-base task may take one within its own `domain_scopes`.

### Routes (A1)

All owner-only, RLS-scoped:
`GET /api/tasks/{id}/attachments`,
`POST /api/tasks/{id}/attachments` (streamed upload; refused on declared length past the cap,
the disk floor, or the tenth; stamped `domain_for_session(task.domain_scopes)` as a chat
upload is stamped),
`POST /api/tasks/{id}/attachments/from-artifacts` (`{items: [{chat_id, key} | {kept_id}]}`;
each item is copied or refused on its own, with the reason),
`PATCH /api/tasks/{id}/attachments/{aid}` (name, note, read at start),
`POST /api/tasks/{id}/attachments/reorder`,
`PUT /api/tasks/{id}/attachments/{aid}/file` (replace),
`GET /api/tasks/{id}/attachments/{aid}/file` (open, served `nosniff`),
`DELETE /api/tasks/{id}/attachments/{aid}`, and
`GET /api/tasks/{id}/attachable?from=runs|kept|chat&chat=<id>` for the picker: the task's last
8 runs, the Kept shelf, or one chat picked from All chats, each item flagged when the task's
runs can't read it. The code is `tasks/attachments.py` and `api/task_attachments.py`.

### A run (A1)

- At the run's start, `runner.py` lists the attachments **under the run's scoped read
  context** (`attachment_scopes`, not the unscoped `owner_ctx` it starts with), so a row the
  run can't read (say the owner narrowed the task's scopes later) is skipped and never named;
  the Edit task page flags it. Each one it can read is shelved into the run's new chat as a
  `turn_attachments` row (`shelved`, the new `from_task_attachment` column set, its
  `domain_code` copied) over the same blob. No bytes
  are copied. Every by-key tool then works unchanged, since the file is "uploaded into this
  chat".
- A run today opens on two messages, the time and the prompt (`runner.py`). A third, *Attached
  to this task*, follows them: one line per attachment, then the text of any marked *Read at
  start*. File text passes through `briefs.neutralize_boundary` and sits inside
  `<untrusted_external_data>`, because a file picked from a web save may carry outside words.
  The owner's prompt and each note are the owner's words and sit outside it.
- That message is the run's own. A reply the owner sends in the run's chat later carries the
  attachments' keys in its history (`[Added to Artifacts, not sent — att:…]`), not their notes
  or text, so Jerv opens a file again by its key when a follow-up needs it.
- Copying from Artifacts refuses a note's conversation (its scopes move with its note, so a
  card's domain can't be read off the chat), a Coder chat and a builder, and holds the blob's
  lock (`blob_refs.lock_blobs`) through the row's commit, so a chat delete can't free it in
  between.
- The run's chat shows *Brought from the task* under its task-run marker (mock F), and its
  Artifacts tab a *From the task* section, read only (mock G). A run's own file can be
  long-pressed to *Add to the task*.

### The task pad (A3)

The shared pads thread builds the backend in its S4: the allowance switch on the task, the pad
tools present in a run only while it is on, the per-run grant window, and owner routes to
read, edit, see the history of and restore the pad. This plan builds the Edit task page's
*Task pad* row and sheet (mock E) against those routes, and *View pad* opens the shared pad
view (`../mocks/shared-pads/` screens 7 and 8, without the Chats tab).

### The PWA (A2)

On the Edit task page (`frontend/src/screens/TasksScreen.tsx`, summary rows, owner's pick B of
`../mocks/task-editor/`) two rows join after *Tools*: **Attachments** (*4 · 1 read at start*)
and **Task pad** (*On · edited Dec 20*). Their sheets live in a new `TaskAttachments.tsx`, so
the future-tasks build (F4) and this one touch the editor in two lines only. The sheets:
the attachment list with *Upload a file* and *From Artifacts* (mock B), the picker (mock C),
one attachment's sheet with its note, *Read at start · When it needs it*, where it came from,
*Remove · Replace… · Save* (mock D). `reference/DESIGN.md` "Tasks: the Edit task page" grows
both rows.

## 5. Waves

- **A0 · Decisions and mocks.** This doc and `../mocks/task-attachments/`.
- **A1 · Store, routes, run.** ✅ Migration (`task_attachments` and
  `turn_attachments.from_task_attachment`), RLS and its isolation tests, the
  `BLOB_REFERENCES` entry, the routes, the snapshot from Artifacts, shelving into the run, the
  attachments message. Merges through
  `scripts/premerge-migrations.py --merge`.
- **A2 · PWA.** ✅ The *Attachments* row and its sheets, the picker, the run chat's
  *Brought from the task* card, the shelf's *from the task, read only* tag. DESIGN.md. The
  shelf tags task copies in place rather than grouping them under a *From the task* heading,
  and *Add to the task* moved to A3.
- **A3 · Task pad toggle.** ✅ The task pad's switch and *Open* were built by shared pads S4
  as the Edit task page's *Pads* row (*Its own pad*), not a second *Task pad* row. This wave
  built the run shelf's *Add to the task*: in a task run's chat, a long-pressed artifact's menu
  copies it into the task that ran it (`GET /api/sessions/{id}/task`,
  `POST /api/sessions/{id}/add-to-task`), by the picker's rules.
  Open (security review, low, shared with the picker): a document card is stamped from its
  chat's scopes *now*, so a knowledge-base run chat the owner re-scopes from health to general
  would stamp its earlier health documents general. Stamping from the turn that made the card
  closes it.
- **A4 · On-box sign-off.** The owner attaches a guide and a template to a real task, turns
  its pad on, runs it twice, and checks the second run read the guide and the first run's pad
  lines.

## 6. Tests

- RLS: a non-owner reads and writes no `task_attachments` row; a general-scoped context reads
  no health row; an owner-scoped (run) context writes none.
- A Jerv task refuses a health chat's file, by the route and in the picker list.
- Upload past 512 MB, below the disk floor, or as the eleventh is refused before the body is
  read.
- Deleting the source chat leaves the attachment readable (its blob is referenced); deleting
  the task removes its rows.
- A run whose scopes no longer cover a row neither shelves nor names it.
- A run's chat lists each attachment by key, holds the *Read at start* text within 2,000
  tokens and inside the fence, and `run_python` and `cast_to_tv` open one by key.
- Replace keeps name, note and position; the next run gets the new bytes.
