---
name: resist
version: 1
permission: read
params:
  type: object
  properties:
    resist:
      type: boolean
      description: true to resist (pay stress, reduce the harm), false to take it.
  required:
  - resist
---
Decide whether to resist the harm coming for your character. Resisting costs 6 minus your best
die in stress, and takes a level off the harm.
