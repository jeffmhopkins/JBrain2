---
name: attack
version: 1
permission: read
params:
  type: object
  properties:
    attacker:
      type: string
      description: A crew seat (s1 to s4), or an NPC's id from the fight list.
    target:
      type: string
      description: A crew seat, or an NPC's id from the fight list.
    damage:
      type: string
      description: 'The weapon''s damage dice, such as "3D", "3D-3" or "2D+2", from the rules
        or the adventure.'
    why:
      type: string
      description: One sentence the player sees, such as "Ines fires at the guard by the door."
    skill:
      type: string
      description: 'A crew attacker''s weapon skill with its speciality, such as "Gun Combat
        (slug)" or "Melee (blade)". Default "Gun Combat".'
    characteristic:
      type: string
      description: 'A crew attacker''s characteristic: DEX for guns and most blades, STR for a
        heavy blow. Default DEX.'
    range_band:
      type: string
      description: 'Optional: close combat, short, normal, long or extreme. The engine adds
        the range DM.'
    reaction:
      type: string
      description: 'Optional: dodge or parry, when the target reacts (their player says so,
        or an NPC who would). The engine takes the target''s DEX or skill off the attack, and
        the target pays DM-1 on their own next action for each reaction, and dodges each
        full-auto attack separately. Only an attack in close combat can be parried.'
    aim:
      type: integer
      description: 'Optional: Minor Actions the attacker spent aiming first, 1 to 6, +1 each.
        Lost with burst or full auto.'
    cover:
      type: string
      description: 'Optional, shots only: the target fights from cover (DM-2). For a target
        hiding wholly behind it, also name the cover (vegetation, tree trunk, stone wall,
        civilian vehicle, armoured vehicle, fortifications) and set hiding.'
    hiding:
      type: boolean
      description: 'Optional: the target is hiding wholly behind the named cover and not
        attacking, so the cover adds its armour (p74).'
    prone:
      type: boolean
      description: 'Optional, shots only: the target is lying prone (DM-1).'
    fire:
      type: string
      description: 'Optional: single (default), burst or full auto, for a weapon with the Auto
        trait. A burst adds Auto to damage; full auto makes Auto attacks at the target, rolled
        one after another.'
    auto:
      type: integer
      description: 'With burst or full auto: the weapon''s Auto score.'
    boon:
      type: boolean
    bane:
      type: boolean
    dms:
      type: array
      description: 'Optional, up to four more DMs the book leaves to you, each {source,
        value}. Aiming, cover, prone and reactions have their own fields.'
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
    armour:
      type: integer
      description: 'Optional: the target''s armour. An NPC''s comes from the fight list; give a
        Traveller''s from what they wear.'
    ap:
      type: integer
      description: 'Optional: the weapon''s AP trait, which ignores that much armour.'
    melee:
      type: boolean
      description: 'Optional: a blow in close combat, which adds the attacker''s STR DM to
        damage.'
  required:
  - attacker
  - target
  - damage
  - why
---
One attack in a fight: an Average (8+) check with the attacker's weapon skill and
characteristic, then on a hit the weapon's damage plus the Effect, less armour. Damage comes off
END first, then STR or DEX; one of STR or DEX at 0 is unconscious, all three at 0 is dead. The
engine does all of it. A crew member who picks their own dice is asked to roll; this ends your
turn.
