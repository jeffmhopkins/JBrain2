---
name: npc_update
version: 1
permission: read
params:
  type: object
  properties:
    npc:
      type: string
      description: The roster key shown in brackets on the sheet.
    wants:
      type: string
      description: Optional new hidden aims.
    known:
      type: string
      description: 'Optional: what the crew knows of them now. Someone the crew has not met yet joins what the table sees when you first set this.'
    notes:
      type: string
      description: 'Optional hidden notes: what they did, what they hold against the crew.'
  required:
  - npc
---
Update a person on the roster after the crew learns more or they change.
