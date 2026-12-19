---
name: check_helpers
version: 1
permission: web
cost_class: cheap
params:
  type: object
  properties:
    ids:
      type: array
      items:
        type: string
      description: Optional. The helper ids or labels to look at. Omit for every helper.
  required: []
examples:
  - {}
---
Look in on the helpers you started this turn WITHOUT waiting. Returns at once with each
running helper's stats (time alive, steps, tool calls, how much it has thought and written,
its context size, its last search or fetch, and any question it is waiting on you to
answer), and the summary of any helper that finished since you last read, once.

Use it between your own steps when you want more than the news that comes with your tool
results, for example to decide whether a slow helper needs direction or a stop.
