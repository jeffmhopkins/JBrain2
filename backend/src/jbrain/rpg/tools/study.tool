---
name: study
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: 'The Traveller''s seat: s1, s2, s3 or s4.'
    skill:
      type: string
      description: 'Optional: the skill the player says their Traveller sets out to learn, with
        a speciality to train it past level 0, such as "Pilot (small craft)". Starting another
        drops the one under way. Only when the player chooses it.'
    weeks:
      type: integer
      description: 'Optional: weeks of the time just passed that the Traveller gave wholly to
        study (1 to 52), such as a week in jump spent with a course on the ship''s computer.
        Leave it out to call a finished study period''s check.'
    why:
      type: string
      description: What the study is, in a few words (a course, a teacher, practice in the
        engine room).
  required:
  - seat
  - why
---
Training between adventures: a Traveller raises one skill in study periods of eight weeks. Count
weeks only when they were truly spent studying. When a period's eight weeks are in, the engine
calls its Average (8+) EDU check (a physical characteristic for Athletics); success counts the period, and the skill rises once the
Traveller has as many periods as the new level (one for level 0).
