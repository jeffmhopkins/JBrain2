---
name: plan
version: 8
permission: web
side_effecting: true
params:
  type: object
  properties:
    title:
      type: string
      description: A short name for the whole plan, e.g. "Compare carry-on backpacks".
    tasks:
      type: array
      description: >-
        The WHOLE task list, every time: this replaces the list, so send every task you want
        kept, with its current status. Times are recorded for you.
      items:
        type: object
        properties:
          id:
            type: string
            description: >-
              A short stable id, "t1", "t2", and "t2.1" for a sub-task. Keep a task's id the
              same on every rewrite; that is how its notes and times stay attached.
          title:
            type: string
            description: One concrete action, e.g. "Find every candidate on the ballot".
          status:
            type: string
            description: >-
              One of todo, active, done, blocked, skipped. Exactly one task is active while
              you work on it.
          result:
            type: string
            description: >-
              When the task is done, its outcome in one line, e.g. "5 candidates found". The
              full findings go in an update_task note.
          subtasks:
            type: array
            description: Optional sub-tasks, one level deep, with the same fields.
            items:
              type: object
              properties:
                id:
                  type: string
                title:
                  type: string
                status:
                  type: string
                result:
                  type: string
              required: [title]
        required: [title]
    new_plan:
      type: boolean
      description: >-
        true starts a separate new plan for a different goal instead of rewriting the current
        one. Leave it out to update the current plan. A finished plan always starts a new one.
    template:
      type: string
      description: >-
        Optional. Start a new research plan from a saved template instead of writing
        `tasks`: candidate_profile or candidate_profile_v2. The template fixes the tasks and
        gives each one a brief you see while working it. Use it for a candidate profile.
    variables:
      type: object
      description: >-
        With `template`: its values, e.g. {"candidate": "Jane Doe", "office": "U.S. Senate
        (Florida)"}. A missing one is refused.
  required: []
examples:
  - title: Compare carry-on backpacks
    tasks:
      - {id: t1, title: Find the most-recommended 35-45 L carry-ons, status: active}
      - {id: t2, title: Compare capacity, weight and warranty, status: todo}
      - {id: t3, title: Write the comparison, status: todo}
---
Write the plan for THIS conversation as tasks. Called with no `tasks` and no `template`, it
saves nothing and shows the current plan: its tasks, notes and whether it is approved. Use it for work with several real steps, so
the owner can see where you are. This writes the whole list; to move one task as you work
(mark it `active` or `done`, add a progress line, break it into sub-tasks) use the cheaper
`update_task`, which also records a task's findings as a `note`. Keep the card moving with the
work: close each task as it finishes (in one turn, beside the next task's first call; in an
approved plan's one-task turn, as its last call). Rewrite the list with `plan` whenever you
learn something that changes the top-level tasks. If the items are not known until an early
task finds them, say so in the plan before the owner approves it (for example "Profile each
candidate found in t1") and add them as that task's sub-tasks once found.

A new plan waits for the owner's approval, and nothing of it is worked before then: say in a
line or two what it covers, then make this your turn's last call, because the turn ends on it
and the owner is shown the plan to approve. Once they approve it runs on its own across turns
(with the owner's auto-approve on, the result says it is approved and the turn goes on). You
can never approve it yourself. Sub-tasks, statuses, results
and progress never need approval. Changing the approved work itself (a new top-level task,
rewording any task, or renaming the plan) sends it back for approval, so tell the owner what
changed when that happens. If you need the owner's answer before you can go on, ask with
`ask_owner`.

Keep tasks to concrete actions, a tool call or a deliverable. No ceremony tasks ("confirm",
"review", "deliver"), and no caveats in task titles: those belong in your reply.
