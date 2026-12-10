---
name: rpg_character_describe
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    character_id:
      type: integer
      description: The character's id, from rpg_characters.
    field:
      type: string
      enum: [look, history]
      description: "`look`: how they look now (at most 400 characters). `history`: who they were before play (at most 1500)."
    text:
      type: string
      description: The whole new text for that field. It replaces what is there.
  required: [character_id, field, text]
---
Rewrite a character's current appearance or written history, only when the owner asks. It
replaces the field whole, so read the character first and keep what should stay. It never
changes the sheet (stats, skills, gear). The history waits while a game still going seats them.
