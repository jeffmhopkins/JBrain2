---
name: declare
version: 1
permission: read
params:
  type: object
  properties:
    text:
      type: string
      description: 'What your character does, in one or two short sentences (under 40 words),
        with at most one short spoken line. Plain text.'
  required:
  - text
---
Say what your character does and says now that the spotlight is on you.
