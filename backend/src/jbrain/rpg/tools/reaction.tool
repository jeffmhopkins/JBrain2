---
name: reaction
version: 1
permission: read
params:
  type: object
  properties:
    npc:
      type: string
      description: Who is reacting, as the players know them.
    toward:
      type: string
      description: 'Optional: the seat of the Traveller they are reacting to (s1 to s4).'
    why:
      type: string
      description: What they are reacting to, in one sentence the players see.
    dms:
      type: array
      description: 'Optional, up to four DMs the situation gives, each {source, value}, such
        as {"source": "the crew saved her brother", "value": 2}.'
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
  - npc
  - why
---
Roll how a person the crew meets first reacts to them, on the rules pack's reaction table, in
the open. If the pack has none, the rulebook settles it with a check instead (Persuade, Diplomat,
Carouse or Streetwise): use call_for_check.
