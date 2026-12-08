---
name: declare
version: 1
permission: read
params:
  type: object
  properties:
    text:
      type: string
      description: 'One thing your character does, first person, aiming under 20 words, with
        at most one short spoken line; or a short question to the GM, then what you do. Plain
        text.'
  required:
  - text
---
Say what your character does and says now that the spotlight is on you.
