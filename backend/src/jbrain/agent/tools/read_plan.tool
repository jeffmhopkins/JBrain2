---
name: read_plan
version: 2
permission: web
params:
  type: object
  properties: {}
  required: []
---
Read the current plan for THIS conversation: its tasks with their ids, statuses and one-line
results, the notes recorded on it, and whether the owner has approved it. An approved plan is
also given to you at the start of every turn, so call this mainly to see a draft again, or
when the owner refers to "the plan" and it is not in front of you. Returns "(no plan yet)"
when this conversation has none.
