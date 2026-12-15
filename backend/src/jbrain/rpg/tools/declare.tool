---
name: declare
version: 3
permission: read
params:
  type: object
  properties:
    text:
      type: string
      description: 'Your beat, first person, about 60 words at most: what your character
        does, with up to three short spoken lines in quotation marks, often one to a
        crewmate; a short question to the GM may come first. Plain text.'
    to:
      type: string
      description: 'Optional: the name of the crewmate your spoken line is for, when you talk
        to one of them (a plan, a question, a doubt, a joke). They may answer before the GM
        goes on.'
    log:
      type: string
      description: 'Optional. One short line for your campaign log, only when something is
        worth remembering in later games: a name, a debt, a promise, a lead, a grudge. Plain
        text, under 30 words. Leave it out on most turns.'
  required:
  - text
---
Say what your character does and says now that the spotlight is on you.
