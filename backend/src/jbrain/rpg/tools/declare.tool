---
name: declare
version: 2
permission: read
params:
  type: object
  properties:
    text:
      type: string
      description: 'One thing your character does, first person, aiming under 20 words, with
        at most one short spoken line; or a short question to the GM, then what you do. Plain
        text.'
    log:
      type: string
      description: 'Optional. One short line for your campaign log, only when something is
        worth remembering in later games: a name, a debt, a promise, a lead, a grudge. Plain
        text, under 30 words. Leave it out on most turns.'
  required:
  - text
---
Say what your character does and says now that the spotlight is on you.
