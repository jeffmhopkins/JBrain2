---
name: traveller_rules_search
version: 2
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
snippet of each. A snippet only finds the section: open it with traveller_rules_read before you
quote a table, a number or a page. Short queries work best (one or two terms). Finding nothing
means the words aren't there, not that the book is missing: the result says which books are
loaded.
