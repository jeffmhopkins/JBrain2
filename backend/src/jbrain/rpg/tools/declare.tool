---
name: declare
version: 1
permission: read
params:
  type: object
  properties:
    text:
      type: string
      description: 'What your character does and says now, first person, aiming under 40
        words, with at most two short spoken lines; or a short question to the GM, then what
        you do. Plain text.'
    to:
      type: string
      description: 'Optional: the name of the crewmate your spoken line is for, when you talk
        to one of them (a plan, a question, a doubt, a joke). They may answer before the GM
        goes on.'
  required:
  - text
---
Say what your character does and says now that the spotlight is on you.
