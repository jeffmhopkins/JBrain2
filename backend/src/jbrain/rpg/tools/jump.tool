---
name: jump
version: 1
permission: read
params:
  type: object
  properties:
    step:
      type: string
      enum: [plot, engage, arrive]
      description: >-
        plot: the astrogator plots the jump (an Astrogation check). engage: the engineer fires
        the drive on the plotted course (an Engineer (j-drive) check). arrive: the week in jump
        ends and the ship breaks out.
    seat:
      type: string
      description: plot and engage only. The Traveller who makes the check.
    to:
      type: string
      description: plot only. The destination system or world.
    parsecs:
      type: integer
      description: plot only. How far the jump is, in parsecs; at most the ship's jump rating.
    inside_limit:
      type: boolean
      description: engage only. True if the ship is still inside a world's 100-diameter limit.
    unrefined_fuel:
      type: boolean
      description: engage only. True if the tanks hold unrefined fuel the ship's record misses; fuel taken with upkeep refuel is counted by itself.
    maintenance_overdue:
      type: integer
      description: engage only. Months the drive is behind on maintenance; the engine takes the larger of this and the months upkeep recorded as skipped, so leave it 0 unless the ship missed maintenance the engine never saw.
    where:
      type: string
      description: >-
        arrive only, and only after a misjump worse than Effect -2: where the ship comes out, by
        the book's misjump rule.
    why:
      type: string
      description: What is at stake, in a few words.
  required:
  - step
  - why
---
Jump to another system by the rules: plot, then engage, then arrive, one step per call. The
engine rolls each check (or waits on the player's dice), burns a tenth of the hull in fuel per
parsec when the drive fires, rolls the time in jump (148+6D hours) and runs the clock on to it
at arrive. A failed plot is plotted again. A failed engage is a misjump: at Effect -1 or -2 the
engine settles it; worse, look_up_rules misjump and give where at arrive. Scenes may play out in
jump space between engage and arrive.
