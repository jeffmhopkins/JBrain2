---
name: desk_handoff
version: 1
permission: web
cost_class: cheap
params:
  type: object
  properties:
    name:
      type: string
      description: The desk file (desk/table.csv).
    to:
      type: string
      description: The helper's id or label, or "jerv" to take it back.
  required: [name, to]
examples:
  - {name: desk/table.csv, to: "Prices #2"}
---
Hand a desk file to one helper, so that it alone of the crew may change it from then on (a
helper changes only files it owns). Use it when one helper should carry on another's file, or
one you shared. You can still change any desk file yourself.
