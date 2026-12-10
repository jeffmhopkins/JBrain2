---
name: look_up_rules
version: 1
permission: read
params:
  type: object
  properties:
    query:
      type: string
      description: 'A term or a rule to look up, such as "jump drive", "Effect" or "first aid".'
  required:
  - query
---
Look up a term or rule in the rulebook: the glossary entry and the rulebook sections that
match, with pages. Use it before naming a piece of technology, a rule or a term you are not
sure of. The rulebook is the only source of how things work.
