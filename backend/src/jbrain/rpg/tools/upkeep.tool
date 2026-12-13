---
name: upkeep
version: 2
permission: read
params:
  type: object
  properties:
    action:
      type: string
      description: month (pay a month's running costs), maintain (catch up skipped maintenance), refuel, berth (pay a starport's berthing fee), hire, or dismiss.
    name:
      type: string
      description: For hire and dismiss, the crew member's name.
    role:
      type: string
      description: For hire, their job as the book names it (Pilot, Engineer, Steward, ...).
    salary:
      type: integer
      description: For hire, the monthly pay agreed; the book's rate for the role if left out.
    level:
      type: integer
      description: For hire, their skill level in the role (a Steward's counts toward passengers); 1 if left out.
    skip_maintenance:
      type: boolean
      description: For month, true to skip this month's maintenance.
    world:
      type: string
      description: For refuel at a starport and for berth, the world on the world card.
    source:
      type: string
      enum: [starport, gas giant, water]
      description: For refuel; starport if left out.
    tons:
      type: integer
      description: For refuel, tons to take on; enough to fill the tanks if left out.
    seat:
      type: string
      description: For refuel from a gas giant, the pilot, whose Difficult (10+) Pilot check this scene decides the skim.
    why:
      type: string
      description: What happens, in a few words.
  required:
  - action
  - why
---
The ship's running costs, from its account. month pays one month: the mortgage payment,
maintenance, life support for everyone aboard and the hired crew's salaries, all as the rules
set them. Pay it each month of game time that passes. Skipped maintenance puts the ship behind:
each later month the engine rolls 2D + months skipped for a breakdown (8+ is a critical it puts
on the ship), and the jump check takes DM-1 a month, until maintain pays the backlog. refuel
buys fuel at the world's starport at the book's price (class A and B refined, C and D
unrefined, E none) or takes it free from a gas giant (call_for_check the pilot's Difficult
Pilot check first) or water; unrefined fuel gives the jump DM-2 by itself. berth pays the
starport's berthing fee when the ship lands or docks. hire and dismiss change the hired crew
(not the Travellers).
