---
name: encounter
version: 1
permission: read
params:
  type: object
  properties:
    table:
      type: string
      description: 'The rules pack''s random encounter table, by its id or name, for where the
        crew is (a starport, a city, the wilds, space). A wrong or empty name lists the pack''s
        tables.'
    why:
      type: string
      description: Why an encounter is checked now, in a few words.
  required:
  - table
  - why
---
Roll on one of the rules pack's random encounter tables, on the engine's dice. The result is
yours alone: it is kept in your notes, and the players meet it only through the story.
