---
name: npc_add
version: 4
permission: read
params:
  type: object
  properties:
    name:
      type: string
      description: Their name.
    faction:
      type: string
      description: Who they belong to, if anyone.
    voice:
      type: string
      enum:
      - female
      - male
      description: Which kind of voice reads their lines aloud.
    wants:
      type: string
      description: 'Hidden: what they want and what they will do for it.'
    known:
      type: string
      description: What the crew knows of them right now.
    look:
      type: string
      description: 'How they look, as the crew would see them, in one or two plain
        sentences: build, face, hair, clothes, and for an alien or animal its body. Used to
        paint them the same way every time.'
    stats:
      type: object
      description: 'Traveller games only, optional: their fighting numbers, kept on the
        roster so they fight the same next time and carry their wounds: STR, DEX, END, INT,
        EDU, SOC (0 to 15, unnamed ones 7), armour, attack_dm (weapon skill plus its
        characteristic DM) and weapon (name and damage), and for an animal hits, its Hits
        (p80). Use the adventure''s numbers.'
  required:
  - name
  - wants
  - known
---
Add a person you play to the roster, so they keep their name and their aims for the rest of the
campaign. Add anyone the crew meets who may matter again.
