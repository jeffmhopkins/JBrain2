---
name: rpg_characters
version: 2
permission: web
params:
  type: object
  properties:
    character_id:
      type: integer
      description: One character's id, to read their whole sheet. Leave it out to list the roster.
---
The owner's RPG characters. With no id, the roster: each character's id, name, ruleset and
whether a game going now seats them. With an id, that character's full sheet: characteristics,
skills, careers, gear, people, the life term by term, the current appearance and the history.
Read only. A roster or sheet already read in this chat is still above: use it, and read a sheet
only for a question about that character.
