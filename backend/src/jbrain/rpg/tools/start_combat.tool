---
name: start_combat
version: 2
permission: read
params:
  type: object
  properties:
    npcs:
      type: array
      description: 'Everyone the Travellers fight, each {name, STR, DEX, END, armour,
        attack_dm, weapon}. Characteristics 0 to 15 (unnamed ones count as 7); armour is
        their protection; attack_dm is their weapon skill plus its characteristic DM; weapon
        is its name and damage, such as "autopistol 3D-3"; melee is their Melee skill level, for
        parrying. An animal (p80) has hits, its Hits from the book: its damage comes off Hits,
        it may be driven off at half, is unconscious at a tenth and dead at 0. Use the
        adventure''s numbers when it gives them. Someone on the roster with stats comes in by
        npc instead, still hurt from their last fight.'
      items:
        type: object
        properties:
          name:
            type: string
          STR:
            type: integer
          DEX:
            type: integer
          END:
            type: integer
          armour:
            type: integer
          attack_dm:
            type: integer
          weapon:
            type: string
          melee:
            type: integer
          hits:
            type: integer
          npc:
            type: string
            description: 'A roster key, such as "dock-boss": that person fights with the stats
              and wounds the roster holds for them, so give no numbers with it.'
        required:
        - name
    why:
      type: string
      description: What starts the fight, in one sentence.
    ambush:
      type: string
      description: 'Optional: "crew" if the Travellers spring an ambush, "them" if they are
        caught by one.'
    tactics:
      type: string
      description: 'Optional: the crew seat who makes the crew''s Tactics check as the fight
        opens; the engine rolls it and its Effect goes on the whole crew''s initiative (p70).
        Not for a side caught by an ambush.'
    their_tactics:
      type: integer
      description: 'Optional: the other side''s leader''s Tactics skill plus INT DM, for their
        Tactics check on the same terms.'
    seats:
      type: array
      description: 'Optional: only these crew seats are in the fight (default: all who can
        fight).'
      items:
        type: string
  required:
  - npcs
  - why
---
Start a fight. The engine rolls initiative for everyone (2D plus DEX or INT DM, the Effect is
the initiative) and keeps the order and each side's damage. Then run it round by round: each
in initiative order takes one Significant action (such as an attack) and one Minor action
(aim, move, draw), or three Minor actions, plus any reactions (p71). Use attack for every shot
or blow, next_round when everyone has acted, and end_combat when it is over.
