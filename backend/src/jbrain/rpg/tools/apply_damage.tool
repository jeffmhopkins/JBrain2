---
name: apply_damage
version: 3
permission: read
params:
  type: object
  properties:
    target:
      type: string
      description: A crew seat, or in a fight an NPC's id.
    dice:
      type: string
      description: 'The damage dice the rules give, such as "1D" or "3D", which the engine
        rolls: a fall is 1D per two meters fallen, less the Athletics Effect in meters (p76);
        vacuum 1D, 2D, 3D in its first rounds; a disease or poison its listed damage. Give dice,
        points, grapple_effect or rads, one of them.'
    points:
      type: integer
      description: 'Damage already settled, before armor, when the rules give a number and no
        dice.'
    grapple_effect:
      type: integer
      description: 'The Effect of the winning Melee (unarmed) check in a grapple (opposed_check),
        when the winner chooses to hurt: 2 plus the Effect, ignoring armor (p75).'
    rads:
      type: integer
      description: 'Crew only: a dose of radiation in rads, after the armor''s Rad value is
        taken off (p94). The engine adds it to their lifetime total, rolls what the dose does
        at once and takes END for good as the total passes each band (p77). Give nothing
        else with it.'
    why:
      type: string
      description: What caused it, in a few words.
    armour:
      type: integer
      description: 'Optional, and only for what armor stops (fire, a falling beam). Armor never
        stops a fall, a disease, a poison, suffocation or radiation (p76-78), so leave it out
        for those: then none counts.'
    stun:
      type: boolean
      description: 'Optional: stun damage, from a stunner or a blow meant to knock out. It only
        comes off END and an hour''s rest clears it.'
    characteristic:
      type: string
      description: 'Optional: the one characteristic the hazard takes, such as INT for a
        neurotoxin (p76). Left out, damage comes off END, then STR or DEX.'
    second:
      type: string
      description: 'Optional: STR or DEX, where damage past END goes first: the target''s
        choice. Default STR.'
  required:
  - target
  - why
---
Damage that does not come from an attack roll: a fall, fire, vacuum, a disease or poison,
radiation, a grapple. The engine rolls the dice and takes it off END first, then STR or DEX
(or off the one characteristic named). A shot or a thrown grenade is an attack, even one with
Blast: use attack for it.
