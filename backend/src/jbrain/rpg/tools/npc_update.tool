---
name: npc_update
version: 3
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
    look:
      type: string
      description: 'Optional: how they look now, as the crew sees them, in one or two plain
        sentences (build, face, clothes, an alien''s body). Used to paint them.'
    notes:
      type: string
      description: 'Optional hidden notes: what they did, what they hold against the crew.'
    remembers:
      type: string
      description: 'Optional hidden memory, one short line: something this person saw the
        crew do or say to them (who lied, who paid, who drew a gun). It adds to what they
        remember; it never replaces it.'
    stats:
      type: object
      description: 'Traveller games only, optional: set their fighting numbers fresh and
        unhurt (as npc_add''s stats). Only for someone new to a fight or the book''s numbers.'
    rest_days:
      type: integer
      description: 'Traveller games only, optional: days of full rest they have had since
        they were hurt; the engine heals them by the book''s natural healing (an animal''s
        Hits, 1D a day).'
  required:
  - npc
---
Update a person on the roster after the crew learns more or they change.
