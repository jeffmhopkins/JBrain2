---
name: task_note
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    task_id:
      type: string
      description: The id of the task the note belongs to, e.g. "t2". Leave out for a note on the whole plan.
    note:
      type: string
      description: >-
        The substance of the task's work in Markdown: the findings with their sources, a
        comparison, a draft. Not a status line.
  required: [note]
examples:
  - {task_id: t1, note: "Most recommended: Cotopaxi Allpa 35L, Peak Design Travel 45L, Tortuga Travel 40L (Wirecutter, OutdoorGearLab)."}
---
Record what a task found, on the plan, so later tasks and the final write-up can reuse it.
Notes are append-only and come back to you with the plan each turn, so reuse them instead of
gathering the same thing twice. Call it once a task's work is done, then mark the task done
with `plan`. A note does not change any task's status.
