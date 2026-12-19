---
name: stop_helper
version: 1
permission: web
cost_class: cheap
params:
  type: object
  properties:
    id:
      type: string
      description: The helper's id or label.
    reason:
      type: string
      description: A few words on why, kept with its partial result.
  required: [id]
examples:
  - {id: "Artemis next mission", reason: "already answered by the NASA page"}
---
Stop one helper now, leaving the others running. It hands back what it had (its answer so
far, or its thinking), marked stopped, as a result you read like any other. Stop a helper
that is duplicating work, has gone off track after you gave it direction, or is no longer
needed. It is not restarted; start a new helper if the part still needs doing.
