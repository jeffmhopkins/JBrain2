---
name: encounter
version: 2
permission: read
params:
  type: object
  properties:
    table:
      type: string
      description: 'The rules pack''s random encounter table, by its id or name, for where the
        crew is (a starport, a city, the wilds, space), or one of its quick patron, mission,
        target, opposition, Allies and Enemies or quirk tables. A wrong or empty name lists
        the pack''s tables.'
    why:
      type: string
      description: Why an encounter is checked now, in a few words.
    daily_check:
      type: boolean
      description: 'Optional: roll the book''s daily 1D first, as space encounters do (p145);
        only a 6 goes on to the table.'
    dms:
      type: array
      description: 'Optional, up to four DMs, each {source, value}, such as the location DM
        the book gives for space ({"source": "Settled Space", "value": 1}). On a D66 table
        they go on the first die only.'
      items:
        type: object
        properties:
          source:
            type: string
          value:
            type: integer
        required:
        - source
        - value
    distance:
      type: boolean
      description: 'Optional: also roll the Encounter Distance table (p79) for the range
        band at which the crew first becomes aware of it. In space the book uses an
        Electronics (sensors) check instead (p146).'
    distance_dms:
      type: array
      description: 'Optional, up to four Encounter Distance DMs, each {source, value}: the
        terrain the book names and, if the crew is looking for danger, its best Recon.'
      items:
        type: object
        properties:
          source:
            type: string
          value:
            type: integer
        required:
        - source
        - value
  required:
  - table
  - why
---
Roll on one of the rules pack's random encounter tables, on the engine's dice. The result is
yours alone: it is kept in your notes, and the players meet it only through the story. A row
that says to roll on another table is followed.

How often: about every six hours of game time on average, more often when the crew travels
far or draws attention (p86). In space, once a day with daily_check and the location's DM
(p145). A row marked as one the crew must respond to cannot be ignored.
