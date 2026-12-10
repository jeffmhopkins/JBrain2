---
name: traveller_rules_search
version: 1
permission: web
params:
  type: object
  properties:
    query:
      type: string
      description: "Words to find, web style, e.g. jump drive fuel, or a quoted phrase."
  required: [query]
---
Search the owner's Traveller rulebook. Returns the best-matching sections with their pages and a
snippet of each; open one with traveller_rules_read.
