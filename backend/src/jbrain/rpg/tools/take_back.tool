---
name: take_back
version: 1
permission: read
params:
  type: object
  properties:
    why:
      type: string
      description: What was wrong with your last words, in one short sentence, such as "I handed the turn to Mesa before resolving Dave's swing".
  required:
  - why
---
Take back your last words at the table, because the player has shown you they were a mistake:
a rule run wrong, an action skipped or resolved without its roll, a fact that contradicts what
was already said, or the turn handed to the wrong person. Your words stay in the record struck
through, and you then say your turn again, put right. Only words come back: a roll, a change
to a sheet, a new scene, and any note or NPC you recorded stand. Never use it because the player dislikes how things went.
