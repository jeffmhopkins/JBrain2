---
name: attack
version: 3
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
      description: 'The weapon''s damage dice, such as "3D", "3D-3", "2D+2", or "2DD" for a
        destructive weapon (ten times the dice, no Effect added, p74), from the rules or the
        adventure.'
    why:
      type: string
      description: One sentence the player sees, such as "Ines fires at the guard by the door."
    skill:
      type: string
      description: 'A crew attacker''s weapon skill with its specialty, such as "Gun Combat
        (slug)" or "Melee (blade)". Default "Gun Combat".'
    characteristic:
      type: string
      description: 'A crew attacker''s characteristic: DEX for guns and most blades, STR for a
        heavy blow. Default DEX.'
    range_band:
      type: string
      description: 'Optional: close combat, short, normal, long or extreme. The engine adds
        the range DM. Or give distance_m instead.'
    distance_m:
      type: number
      description: 'Optional, instead of range_band: meters to the target. With the weapon''s
        Range in weapon_range_m the engine finds the band (p73), and past 100 m every shot is
        Extreme unless the weapon has Scope and the attacker aimed (p75).'
    weapon_range_m:
      type: integer
      description: 'With distance_m: the weapon''s Range in meters, from the rules.'
    scope:
      type: boolean
      description: 'With distance_m: the weapon has the Scope trait (or the shooter wears armor
        that gives it).'
    reaction:
      type: string
      description: 'Optional: dodge, parry or dive, when the target reacts (their player says
        so, or an NPC who would). Dodge or parry: the engine takes the target''s DEX or skill
        off the attack, and the target pays DM-1 on their own next action for each reaction,
        and dodges each full-auto attack separately. Only an attack in close combat can be
        parried. Dive (for cover, shots only, p73): DM-2 on every shot at them for the rest of
        the round (DM-1 with nothing to dive behind: leave cover out), with the named cover''s
        armor, and they lose their next actions; the engine keeps it for the round. Nobody
        dodges a Blast weapon.'
    aim:
      type: integer
      description: 'Optional: Minor Actions the attacker spent aiming first, 1 to 6, +1 each.
        Lost with burst or full auto, or with a weapon in each hand.'
    laser_sight:
      type: boolean
      description: 'Optional: the weapon has a laser sight, +1 more when aiming (p71).'
    cover:
      type: string
      description: 'Optional, shots only: the target fights from cover (DM-2). For a target
        hiding wholly behind it, also name the cover (vegetation, tree trunk, stone wall,
        civilian vehicle, armored vehicle, fortifications) and set hiding. With reaction dive,
        what they dive behind.'
    hiding:
      type: boolean
      description: 'Optional: the target is hiding wholly behind the named cover and not
        attacking, so the cover adds its armor (p74).'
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
    stun:
      type: boolean
      description: 'Optional: a weapon with the Stun trait (stunner, stunstick, stun grenade).
        Damage only comes off END, less armor; a target taken to END 0 can do nothing for as
        many rounds as the damage went past it, and an hour''s rest clears it all (p75).'
    blast:
      type: integer
      description: 'Optional: the weapon''s Blast trait in meters (a grenade, a rocket). One
        damage roll lands on the target and on everyone in extra_targets, each less their own
        armor. Nobody may dodge it; they may dive for cover.'
    extra_targets:
      type: array
      description: 'With blast: everyone else within the blast''s meters, crew seats or NPC ids.'
      items:
        type: string
    laser:
      type: boolean
      description: 'Optional: a laser weapon. A Traveller''s worn Reflec or Ablat then counts at
        its value against lasers (p94).'
    bulky:
      type: string
      description: 'Optional: "bulky" or "very bulky", the weapon''s trait. The engine takes
        the penalty from the attacker''s STR (p75).'
    dual:
      type: boolean
      description: 'Optional: attacking with a weapon in each hand, DM-2, no aiming (p75).'
    target_moved_m:
      type: number
      description: 'Optional: meters the target moved relative to the attacker this round,
        DM-1 per full 10 m (p71).'
    smart_tl:
      type: integer
      description: 'Optional, Smart trait: the weapon''s TL; give target_tl too (p75).'
    target_tl:
      type: integer
      description: 'With smart_tl: the TL of the target''s gear or armor.'
    break_away:
      type: boolean
      description: 'Optional: the free attack, DM+2, on a foe who moves away while locked in
        close combat (p73).'
    second:
      type: string
      description: 'Optional: STR or DEX, where damage past END goes first: the target''s
        choice (ask a crew target''s player). Default STR.'
    boon:
      type: boolean
    bane:
      type: boolean
    dms:
      type: array
      description: 'Optional, up to four more DMs the book leaves to you, each {source,
        value}. Range, aiming, cover, prone, reactions, Bulky, two weapons, a fast target,
        Smart, a break-away and the attacker''s armor skill have their own fields or are the
        engine''s.'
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
      description: 'Optional: the target''s armor, only to override. An NPC''s comes from the
        fight list (give it here for an NPC in Reflec or Ablat shot by a laser), a Traveller''s
        from the armor they wear (gear change wear).'
    ap:
      type: integer
      description: 'Optional: the weapon''s AP trait, which ignores that much armor.'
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
characteristic, then on a hit the weapon's damage plus the Effect, less armor. Damage comes off
END first, then STR or DEX; one of STR or DEX at 0 is unconscious, all three at 0 is dead. An
animal fought with Hits loses Hits instead. The engine does all of it, and a Traveller wearing
armor without its skill takes that penalty on the roll. A crew member who picks their own dice
is asked to roll; this ends your turn. A grapple is not an attack: run it as an opposed_check
of Melee (unarmed), and if the winner deals damage, apply_damage with grapple_effect.
