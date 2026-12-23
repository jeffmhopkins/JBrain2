---
name: work_step
version: 1
permission: read
cost_class: cheap
params:
  type: object
  properties:
    step:
      type: string
      description: The step to move, by its id from your plan, e.g. "t2" or "t2.1".
    status:
      type: string
      description: >-
        Optional new status: todo, active, done, blocked or skipped. Mark a step active as
        you start it and done the moment it is finished.
    result:
      type: string
      description: Optional. When the step is done, its outcome in one line.
    note:
      type: string
      description: >-
        Optional. A comment on the step: what it found, a problem, how you worked around it.
    add_substeps:
      type: array
      description: >-
        Optional. Break a top-level step into your own sub-steps, as short concrete titles;
        they are added as todo with ids like "t2.1".
      items: {type: string}
  required: [step]
examples:
  - {step: t1, status: active}
  - {step: t1, add_substeps: ["Check the left page", "Check the right page"]}
  - {step: t1.1, status: done, result: "2 cut-off captions", note: "Bottom of column 1 ends mid-sentence."}
---
Work the plan jerv gave you, one step at a time. Each call moves one step (its status, a
one-line result, a comment, your own sub-steps) and shows the plan as it stands. jerv hears
of each step you finish as you finish it, and gets the whole plan back, with your results
and comments, beside your summary. You never need anyone's approval to change your own plan.
