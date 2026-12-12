---
name: look_up_rules
version: 2
permission: read
params:
  type: object
  properties:
    query:
      type: string
      description: 'A term or a rule to look up, such as "jump drive", "Effect" or "first aid".'
    section:
      type: string
      description: 'Or a rulebook section''s name, as a lookup listed it, to read it whole.'
    book:
      type: string
      description: 'Which rulebook a section is in, only when the same name is in two.'
---
Look up a term or rule in the rulebook: the glossary entry and the rulebook sections that
match, with pages. Use it before naming a piece of technology, a rule or a term you are not
sure of. When a snippet does not settle how a rule works, read its section whole by name. The
rulebook is the only source of how things work.
