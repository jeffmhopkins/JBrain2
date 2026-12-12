---
name: fact
version: 1
permission: read
params:
  type: object
  properties:
    key:
      type: string
      description: 'A short name for the fact, such as "lab door", "where Ines is", "the
        station master''s price". The same key again changes that fact.'
    value:
      type: string
      description: What is true now, in one line, such as "sealed from inside" or "Cr2,000
        on delivery, agreed aloud". Empty retires the fact once it no longer holds.
    visibility:
      type: string
      description: '"table" when every player knows it; "gm" for what only you know, such as
        a door the crew has not reached. Left out, a fact keeps its own, and a new one is
        "table".'
    keep:
      type: boolean
      description: True to carry it into the campaign's later games (a debt, a standing
        grudge); otherwise it lasts this game.
  required:
  - key
  - value
---
Record what is true right now and must stay true: where each Traveller is, what is open, locked,
broken or on fire, a price or a promise once it is said aloud, a deadline. It sits on your sheet
every turn until you change it, so the world does not drift. Not for items a Traveller carries.
