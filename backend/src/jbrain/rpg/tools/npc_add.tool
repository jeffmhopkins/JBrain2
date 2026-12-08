---
name: npc_add
version: 1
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
    wants:
      type: string
      description: 'Hidden: what they want and what they will do for it.'
    known:
      type: string
      description: What the crew knows of them right now.
  required:
  - name
  - wants
  - known
---
Add a person you play to the roster, so they keep their name and their aims for the rest of the
campaign. Add anyone the crew meets who may matter again.
