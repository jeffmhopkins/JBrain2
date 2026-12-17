---
name: update_task
version: 2
permission: web
side_effecting: true
params:
  type: object
  properties:
    task_id:
      type: string
      description: The task or sub-task to update, e.g. "t2" or "t2.1". Leave it out only for a note on the whole plan.
    status:
      type: string
      description: >-
        Optional new status: todo, active, done, blocked or skipped. Exactly one task is
        active while you work on it.
    result:
      type: string
      description: >-
        Optional. When the task is done, its outcome in one line, e.g. "5 candidates found".
    progress:
      type: string
      description: >-
        Optional. One short progress line the owner sees under the task right away, e.g.
        "Rendered 6 of 12 frames" or "Found 3 sources, reading the second". The card keeps
        the latest dozen.
    note:
      type: string
      description: >-
        Optional. What the task found, in Markdown: the findings with their sources, a
        comparison, a draft. Not a status line. Notes are append-only and come back with the
        plan each turn. Without a task_id, a note on the whole plan.
    add_subtasks:
      type: array
      description: >-
        Optional. New sub-tasks to break this top-level task into, as short concrete
        titles. They are added as todo with ids like "t2.1". Adding them to an approved plan
        does not need the owner's approval.
      items:
        type: string
  required: []
examples:
  - {task_id: t2, status: active, progress: "Pulling the 12 frames and the track into the page"}
  - {task_id: t2, add_subtasks: ["Lay out the 12 clips at 4 s each", "Check rotation coverage"]}
  - {task_id: t2.1, status: done, result: "12 clips placed, 48 s"}
  - {task_id: t1, status: done, result: "3 picks", note: "Most recommended: Cotopaxi Allpa 35L, Peak Design Travel 45L (Wirecutter, OutdoorGearLab)."}
---
Move ONE task of the current plan without resending the whole list: change its status, add
a progress line, write its result, break it into sub-tasks, or record what it found as a
`note`. It is the cheap, quick way to
keep the plan card showing what you are doing right now, so use it often while you work:
mark a task `active` as you start it, add a `progress` line at each real milestone (a batch
rendered, a source read, a problem found and how you are fixing it), and mark it `done` with
its `result` the moment it is finished.

When a task turns out to have several distinct steps, break it down with `add_subtasks` and
work them in order, each `active` then `done`. You can do this on an approved plan without
asking: sub-tasks and statuses don't need the owner's approval. New top-level tasks and
retitled tasks do, so make those with `plan`.

Progress lines are short status, one line each. The substance of the work (findings,
sources, drafts) goes in `note`, so later tasks and the final write-up reuse it instead of
gathering the same thing twice. Record it when the task's work is done, in the same call
that marks it `done`.
